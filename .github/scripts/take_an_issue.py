"""Lets people take an issue by themselves (run by take-an-issue.yml).

/assign on an issue's first line gives it to who wrote the comment, /unassign
gives it back. Maintainers can add a name: /assign @login. Who took an issue and
isn't heard of for 3 days gets one reminder. After 7 days the assignment goes. The
issue itself stays as it is: nothing here closes one or changes its labels.

What was done is read from GitHub each time. Each comment of the bot starts with
a hidden line: what it is about, for whom, whose command it answers, and up to which
comment that person's commands are done with. So a run that is repeated says nothing
twice, and a run finds the commands of those that GitHub dropped.

Usage: python3 take_an_issue.py, with GH_TOKEN, REPO (owner/name) and, from
Actions, GITHUB_EVENT_NAME and GITHUB_EVENT_PATH. After a comment it answers the
commands of that issue. Otherwise it reminds, frees, and answers what was missed.
With --look it writes nothing to GitHub. It says found=true in GITHUB_OUTPUT if
there is something to do, so a token that can write is made only then.
"""

import json
import logging
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import cache, cached_property
from itertools import groupby
from typing import Any
from urllib.parse import quote_plus

LOG = logging.getLogger("take-an-issue")

# LedFx Helper, and who wrote for this script before that app came.
BOTS = {"ledfx-helper[bot]", "github-actions[bot]"}
LABELS = {"good first issue", "help wanted"}
AT_MOST = 2  # issues at once for each person
REMIND_AFTER = timedelta(days=3)
FREE_AFTER = timedelta(days=7)
# The daily run can be late or fail. Between the reminder and the end there is
# always time to answer.
TIME_TO_ANSWER = timedelta(days=3)
# A command that no run answered is answered later, but not after this.
CATCH_UP = timedelta(days=2)
# Who writes more commands than this in a day gets no more answers until later.
ANSWERS_A_DAY = 10

# re.ASCII, because "ſ" would be an "s" without it.
COMMAND = re.compile(
    r"/(?P<verb>assign|unassign)(?:[ \t]+@(?P<login>[a-z0-9][a-z0-9_-]*))?[ \t]*\r?",
    re.IGNORECASE | re.ASCII,
)
MARKER = re.compile(
    r"<!-- ledfx-take-an-issue step=(\S+) for=(\S+) asked-by=(\S+) up-to=(\d+) -->\n"
)
NOBODY = "-"  # the bot spoke by itself


class SomethingToDo(Exception):
    """A run that only looks came to the first thing it would write."""


def gh(method: str, path: str, **fields: object) -> Any:
    """One request to GitHub's API. A list comes whole, with all of its pages."""
    command = ["gh", "api", "--method", method, path]
    if method == "GET":
        command += ["--paginate", "--slurp"]
    if fields:
        command += ["--input", "-"]
    result = subprocess.run(
        command,
        input=json.dumps(fields),
        stdout=subprocess.PIPE,
        encoding="utf-8",
        check=True,
    )
    answer = json.loads(result.stdout or "null")
    if method == "GET":
        if isinstance(answer[0], list):
            return [item for page in answer for item in page]
        return answer[0]
    return answer


def same(one: str, other: str) -> bool:
    """GitHub's names are the same in capitals."""
    return one.lower() == other.lower()


def when(value: str) -> datetime:
    return datetime.fromisoformat(value)


def login_of(user: dict[str, Any] | None) -> str:
    return user["login"] if user else "ghost"  # the account is gone


@dataclass(frozen=True)
class Command:
    verb: str
    login: str | None


def command_in(body: str) -> Command | None:
    """The command, if it is all that the first line has."""
    match = COMMAND.fullmatch(body.split("\n", 1)[0])
    return Command(match["verb"].lower(), match["login"]) if match else None


@dataclass(frozen=True)
class Comment:
    id: int
    login: str
    is_bot: bool
    at: datetime
    edited: bool
    body: str

    @classmethod
    def read(cls, data: dict[str, Any]) -> "Comment":
        login = login_of(data["user"])
        return cls(
            id=data["id"],
            login=login,
            is_bot=login.endswith("[bot]") or (data["user"] or {}).get("type") == "Bot",
            at=when(data["created_at"]),
            edited=data["updated_at"] != data["created_at"],
            body=data["body"] or "",
        )


@dataclass(frozen=True)
class Said:
    """A comment of this script."""

    id: int
    at: datetime
    step: str
    login: str
    asked_by: str
    up_to: int
    text: str

    @classmethod
    def read(cls, comment: Comment) -> "Said | None":
        match = MARKER.match(comment.body) if comment.login in BOTS else None
        if not match:
            return None
        step, login, asked_by, up_to = match.groups()
        text = comment.body[match.end() :]
        return cls(comment.id, comment.at, step, login, asked_by, int(up_to), text)

    @property
    def body(self) -> str:
        return (
            f"<!-- ledfx-take-an-issue step={self.step} for={self.login} "
            f"asked-by={self.asked_by} up-to={self.up_to} -->\n{self.text}"
        )


@dataclass(frozen=True)
class Change:
    """Somebody was assigned, or is no longer."""

    verb: str
    login: str
    by: str
    at: datetime


@dataclass(frozen=True)
class PullRequest:
    login: str
    closed_at: datetime | None


@dataclass
class History:
    """What happened on an issue."""

    comments: list[Comment] = field(default_factory=list)
    said: list[Said] = field(default_factory=list)
    changes: list[Change] = field(default_factory=list)
    pull_requests: list[PullRequest] = field(default_factory=list)

    @classmethod
    def read(cls, timeline: list[dict[str, Any]]) -> "History":
        history = cls()
        for item in timeline:
            match item["event"]:
                case "commented":
                    comment = Comment.read(item)
                    if said := Said.read(comment):
                        history.said.append(said)
                    else:
                        history.comments.append(comment)
                case "assigned" | "unassigned" as event:
                    history.changes.append(
                        Change(
                            event.removesuffix("ed"),
                            login_of(item["assignee"]),
                            login_of(item["actor"]),
                            when(item["created_at"]),
                        )
                    )
                case "cross-referenced":
                    source = item["source"].get("issue") or {}
                    if source.get("pull_request"):
                        history.pull_requests.append(read_pull_request(source))
        return history

    def last_answer_to(self, login: str) -> Said | None:
        answers = [said for said in self.said if same(said.asked_by, login)]
        return answers[-1] if answers else None

    def did(self, verb: str, login: str, since: datetime) -> bool:
        """An earlier run did this already, and then ended before it said so."""
        return any(
            change.verb == verb
            and same(change.login, login)
            and change.by in BOTS
            and change.at >= since
            for change in self.changes
        )

    def changed_by_hand(self, login: str, since: datetime) -> bool:
        return any(
            same(change.login, login) and change.by not in BOTS and change.at > since
            for change in self.changes
        )


def read_pull_request(data: dict[str, Any]) -> PullRequest:
    closed_at = data["closed_at"]
    return PullRequest(login_of(data["user"]), when(closed_at) if closed_at else None)


@dataclass(frozen=True)
class Issue:
    number: int
    is_open: bool
    is_offered: bool
    assignees: list[str]

    @classmethod
    def read(cls, data: dict[str, Any]) -> "Issue":
        return cls(
            number=data["number"],
            is_open=data["state"] == "open",
            is_offered=any(label["name"].lower() in LABELS for label in data["labels"]),
            assignees=[user["login"] for user in data["assignees"]],
        )

    def has(self, login: str) -> bool:
        return any(same(assignee, login) for assignee in self.assignees)


@dataclass(frozen=True)
class Answer:
    step: str
    login: str
    text: str


class Desk:
    """Where issues are taken and given back."""

    def __init__(self, repo: str, now: datetime, *, only_look: bool = False) -> None:
        self.repo = repo
        self.now = now
        self.only_look = only_look
        site = f"https://github.com/{repo}"
        labels = ",".join(f'"{label}"' for label in sorted(LABELS))
        self.issues_page = f"{site}/issues?q="
        free = quote_plus(f"is:issue is:open no:assignee label:{labels}")
        self.free_ones = f"[the list of free ones]({self.issues_page}{free})"
        self.contributing = f"[CONTRIBUTING.md]({site}/blob/HEAD/CONTRIBUTING.md)"
        self.is_maintainer = cache(self._is_maintainer)

    # What GitHub knows

    def _is_maintainer(self, login: str) -> bool:
        answer = gh("GET", f"repos/{self.repo}/collaborators/{login}/permission")
        return answer["permission"] in {"admin", "write"}

    def issue(self, number: int) -> Issue:
        return Issue.read(gh("GET", f"repos/{self.repo}/issues/{number}"))

    def history(self, number: int) -> History:
        path = f"repos/{self.repo}/issues/{number}/timeline?per_page=100"
        return History.read(gh("GET", path))

    def open_issues_of(self, login: str) -> list[int]:
        path = f"repos/{self.repo}/issues?state=open&assignee={login}&per_page=100"
        return [
            item["number"] for item in gh("GET", path) if "pull_request" not in item
        ]

    @cached_property
    def recent_comments(self) -> list[dict[str, Any]]:
        since = (self.now - CATCH_UP).strftime("%Y-%m-%dT%H:%M:%SZ")
        path = f"repos/{self.repo}/issues/comments?since={since}&per_page=100"
        return gh("GET", path)

    @cached_property
    def answered_today(self) -> list[str]:
        """Whose commands were answered in the last day, on any issue: a name for
        each answer."""
        said = [Said.read(Comment.read(data)) for data in self.recent_comments]
        day_ago = self.now - timedelta(days=1)
        return [one.asked_by.lower() for one in said if one and one.at >= day_ago]

    # What the bot does. Nothing else here writes.

    def write(self, method: str, path: str, **fields: object) -> Any:
        if self.only_look:
            raise SomethingToDo
        return gh(method, path, **fields)

    def assign(self, number: int, login: str) -> Issue:
        path = f"repos/{self.repo}/issues/{number}/assignees"
        return Issue.read(self.write("POST", path, assignees=[login]))

    def unassign(self, number: int, login: str) -> Issue:
        path = f"repos/{self.repo}/issues/{number}/assignees"
        issue = Issue.read(self.write("DELETE", path, assignees=[login]))
        if issue.has(login):
            raise RuntimeError(f"#{number} still has its assignee")
        return issue

    def say(self, number: int, answer: Answer, asked_by: str, up_to: int) -> None:
        said = Said(
            0, self.now, answer.step, answer.login, asked_by, up_to, answer.text
        )
        path = f"repos/{self.repo}/issues/{number}/comments"
        self.write("POST", path, body=said.body)

    def note(self, said: Said, up_to: int) -> None:
        """Write into the hidden line that later commands are done with too. GitHub
        tells nobody about an edit."""
        path = f"repos/{self.repo}/issues/comments/{said.id}"
        self.write("PATCH", path, body=replace(said, up_to=up_to).body)

    # Commands

    def answer_commands(self, number: int, new: Comment | None = None) -> None:
        """Answer the commands of an issue in the order they were written, so of two
        people who ask in the same second the first gets it. new is the comment
        that started this run."""
        history = self.history(number)
        # The new one counts as it was first written. Of the others nobody knows
        # what they said before an edit.
        comments = {one.id: one for one in history.comments if not one.edited}
        if new:
            comments[new.id] = new
        waiting = [
            (one, command)
            for _, one in sorted(comments.items())
            if (command := command_in(one.body)) and self.waits(one, command, history)
        ]
        # The same command many times in a row is one command.
        for _, run in groupby(waiting, lambda it: (it[0].login.lower(), it[1])):
            repeats = list(run)
            comment, command = repeats[0]
            last, _ = repeats[-1]
            self.answer(number, history, comment, command, up_to=last.id)
            history = self.history(number)

    def waits(self, comment: Comment, command: Command, history: History) -> bool:
        """Nobody answered it, and nobody has settled it by hand."""
        return (
            not comment.is_bot
            and comment.at >= self.now - CATCH_UP
            and not any(
                same(said.asked_by, comment.login) and said.up_to >= comment.id
                for said in history.said
            )
            and not history.changed_by_hand(command.login or comment.login, comment.at)
        )

    def answer(
        self,
        number: int,
        history: History,
        comment: Comment,
        command: Command,
        up_to: int,
    ) -> None:
        issue = self.issue(number)
        if not issue.is_open:
            return
        asker = comment.login
        too_many = self.answered_today.count(asker.lower()) >= ANSWERS_A_DAY
        if too_many and not self.is_maintainer(asker):
            print(f"#{number}: too many commands of one person today, left alone")
            return
        carry_out = self.take if command.verb == "assign" else self.give_back
        answer = carry_out(issue, history, comment, command.login or asker)
        before = history.last_answer_to(asker)
        changed_something = answer.step in {"taken", "given-back"}
        if before and before.text == answer.text and not changed_something:
            self.note(before, up_to)
        else:
            self.say(number, answer, asker, up_to)
            self.answered_today.append(asker.lower())
        print(f"#{number}: {answer.step}")

    def take(
        self, issue: Issue, history: History, comment: Comment, login: str
    ) -> Answer:
        asker = comment.login
        by_maintainer = self.is_maintainer(asker)
        if not by_maintainer and not same(login, asker):
            return self.only_maintainers(asker)
        if issue.has(login):
            if history.did("assign", login, comment.at):
                return self.taken(login)
            text = f"@{asker}, this one is already with {self.name(login, asker)}."
            return Answer("has-it", asker, text)
        if issue.assignees:
            return self.somebody_has_it(asker, issue.assignees)
        if not by_maintainer:
            if not issue.is_offered:
                text = (
                    f"Thank you for the offer, @{asker}! A maintainer has to agree to "
                    "this one first, so please write here what you have in mind. "
                    f"What you can take at once is in {self.free_ones}."
                )
                return Answer("not-offered", asker, text)
            if len(self.open_issues_of(login)) >= AT_MOST:
                theirs = quote_plus(f"is:issue is:open assignee:{login}")
                text = (
                    f"@{asker}, you have [{AT_MOST} issues]({self.issues_page}{theirs}) "
                    "already, and that is the most at once. When one is done, or you "
                    "give it back there with `/unassign`, you are welcome to this one."
                )
                return Answer("too-many", asker, text)
        issue = self.assign(issue.number, login)
        if not issue.has(login):
            # GitHub doesn't call this an error: it leaves the name out.
            text = (
                f"@{asker}, GitHub doesn't let me give this issue to "
                f"{self.name(login, asker)}. It takes only people who wrote a comment "
                "here or who work on LedFx."
            )
            return Answer("refused", asker, text)
        others = [other for other in issue.assignees if not same(other, login)]
        if others:  # somebody was assigned by hand in the same moment
            self.unassign(issue.number, login)
            return self.somebody_has_it(asker, others)
        return self.taken(login)

    def give_back(
        self, issue: Issue, history: History, comment: Comment, login: str
    ) -> Answer:
        asker = comment.login
        if not same(login, asker) and not self.is_maintainer(asker):
            return self.only_maintainers(asker)
        if issue.has(login):
            issue = self.unassign(issue.number, login)
        elif not history.did("unassign", login, comment.at):
            text = f"@{asker}, this issue isn't with {self.name(login, asker)}."
            return Answer("not-theirs", asker, text)
        if same(login, asker):
            text = f"Thank you for saying so, @{login}. {self.free_again(issue)}"
        else:
            text = (
                f"@{login}, a maintainer took your name off. {self.free_again(issue)}"
            )
        return Answer("given-back", login, text)

    # What it says. An @ only before the name of the person it is about: GitHub
    # tells whoever has one.

    def name(self, login: str, asker: str) -> str:
        return "you" if same(login, asker) else f"**{login}**"

    def only_maintainers(self, asker: str) -> Answer:
        text = (
            f"@{asker}, only maintainers can do that for somebody else. "
            "`/assign` and `/unassign` without a name are for yourself."
        )
        return Answer("only-maintainers", asker, text)

    def somebody_has_it(self, asker: str, assignees: list[str]) -> Answer:
        names = " and ".join(f"**{assignee}**" for assignee in assignees)
        text = (
            f"Thank you for the offer, @{asker}! This one is with {names} already, "
            f"but you may like one from {self.free_ones}."
        )
        return Answer("somebody-has-it", asker, text)

    def taken(self, login: str) -> Answer:
        text = f"It's yours, @{login}, thank you!"
        if not self.is_maintainer(login):
            text += (
                f" {self.contributing} says where to begin. A draft pull request that "
                "names this issue or a comment here keeps it yours: after "
                f"{FREE_AFTER.days} days without either it goes back to the list. "
                "`/unassign` gives it back at once."
            )
        return Answer("taken", login, text)

    def free_again(self, issue: Issue) -> str:
        if issue.is_offered and not issue.assignees:
            return (
                f"The issue stays open and is back in {self.free_ones}, and you can "
                "take it again any time with `/assign`."
            )
        return "The issue stays open. If you want it back later, write it here."

    # Every day

    def look_after(self) -> bool:
        """Answer what was missed, then remind and free. One issue that fails doesn't
        keep the others waiting. True when all went well."""
        missed = [
            int(data["issue_url"].rsplit("/", 1)[1])
            for data in sorted(self.recent_comments, key=lambda data: data["id"])
            if "/pull/" not in data["html_url"] and command_in(data["body"] or "")
        ]
        path = f"repos/{self.repo}/issues?state=open&assignee=*&per_page=100"
        assigned = [
            item["number"] for item in gh("GET", path) if "pull_request" not in item
        ]
        well = True
        for work, numbers in (
            (self.answer_commands, dict.fromkeys(missed)),  # each issue once
            (self.remind_or_free, sorted(assigned)),
        ):
            for number in numbers:
                try:
                    work(number)
                except SomethingToDo:
                    raise
                except Exception as error:
                    LOG.exception("#%d", number)
                    print(f"::error::#{number}: {type(error).__name__}: {error}")
                    well = False
        return well

    @cached_property
    def pull_requests(self) -> list[tuple[PullRequest, str]]:
        """Those that are open, or were until a moment that still counts, each with its
        title and text. The issue's own history has those that name it in their text,
        but not in the title alone."""
        since = (self.now - FREE_AFTER).strftime("%Y-%m-%dT%H:%M:%SZ")
        closed = f"repos/{self.repo}/issues?state=closed&since={since}&per_page=100"
        found = gh("GET", f"repos/{self.repo}/pulls?state=open&per_page=100")
        found += [data for data in gh("GET", closed) if "pull_request" in data]
        return [
            (read_pull_request(data), f"{data['title']}\n{data['body'] or ''}")
            for data in found
        ]

    def remind_or_free(self, number: int) -> None:
        issue = self.issue(number)
        if not issue.is_open:
            return
        history = self.history(number)
        names_it = re.compile(rf"(?:#|/issues/){number}(?!\d)")
        history.pull_requests += [
            pull_request
            for pull_request, text in self.pull_requests
            if names_it.search(text)
        ]
        for login in issue.assignees:
            self.remind_or_free_one(issue, history, login)

    def remind_or_free_one(self, issue: Issue, history: History, login: str) -> None:
        changes = [change for change in history.changes if same(change.login, login)]
        if not changes or changes[-1].verb != "assign" or changes[-1].by not in BOTS:
            return  # assigned by hand
        if self.is_maintainer(login):
            return
        theirs = [one for one in history.pull_requests if same(one.login, login)]
        if any(one.closed_at is None for one in theirs):
            return  # it waits for our review
        # Who has the issue may have no comment here: it was deleted, or a
        # maintainer gave them the issue.
        signs = [changes[-1].at]
        signs += [one.at for one in history.comments if same(one.login, login)]
        signs += [one.closed_at for one in theirs if one.closed_at]
        quiet_since = max(signs)
        said = {
            one.step: one
            for one in history.said
            if one.asked_by == NOBODY
            and same(one.login, login)
            and one.at >= quiet_since
        }
        quiet = self.now - quiet_since
        reminder = said.get("reminder")
        if not reminder:
            if quiet >= REMIND_AFTER:
                text = (
                    f"Hi @{login}, are you still on this one? A short comment here or "
                    "a draft pull request that names this issue keeps it yours. "
                    "Without either it goes back to the list in a few days. That is "
                    "fine too, and you can take it again any time."
                )
                self.say(issue.number, Answer("reminder", login, text), NOBODY, 0)
                print(f"#{issue.number}: reminder")
        elif quiet >= FREE_AFTER and self.now - reminder.at >= TIME_TO_ANSWER:
            # Said first: a run that ends in between is made good by the next one.
            if "freed" not in said:
                left = [one for one in issue.assignees if not same(one, login)]
                text = (
                    f"@{login}, it has been quiet here for {FREE_AFTER.days} days, so I "
                    f"took your name off. {self.free_again(replace(issue, assignees=left))}"
                )
                self.say(issue.number, Answer("freed", login, text), NOBODY, 0)
            self.unassign(issue.number, login)
            print(f"#{issue.number}: freed")


def work(desk: Desk) -> bool:
    """What this run is for. True when all went well."""
    if os.environ.get("GITHUB_EVENT_NAME") != "issue_comment":
        return desk.look_after()
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as file:
        event = json.load(file)
    desk.answer_commands(event["issue"]["number"], Comment.read(event["comment"]))
    return True


def main() -> int:
    only_look = sys.argv[1:] == ["--look"]
    desk = Desk(os.environ["REPO"], datetime.now(UTC), only_look=only_look)
    try:
        return 0 if work(desk) else 1
    except SomethingToDo:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as file:
            file.write("found=true\n")
        return 0


if __name__ == "__main__":
    sys.exit(main())

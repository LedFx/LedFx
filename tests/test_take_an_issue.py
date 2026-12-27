"""/assign, /unassign and the reminder: .github/scripts/take_an_issue.py, run by
take-an-issue.yml. A stand-in plays GitHub."""

import importlib.util
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TypedDict, cast
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "take_an_issue.py"
WORKFLOW = ROOT / ".github" / "workflows" / "take-an-issue.yml"
_spec = importlib.util.spec_from_file_location("take_an_issue", SCRIPT)
assert _spec and _spec.loader
take_an_issue = importlib.util.module_from_spec(_spec)
sys.modules["take_an_issue"] = take_an_issue  # its dataclasses look there
_spec.loader.exec_module(take_an_issue)

REPO = "LedFx/LedFx"
BOT = "ledfx-helper[bot]"
BOT_UNTIL_2026 = "github-actions[bot]"
START = datetime(2026, 12, 26, 12, tzinfo=UTC)
FREE_LIST = "no%3Aassignee"


class User(TypedDict):
    login: str
    type: str


class Label(TypedDict):
    name: str


class IssueData(TypedDict):
    number: int
    state: str
    labels: list[Label]
    assignees: list[User]


class CommentData(TypedDict):
    id: int
    user: User
    body: str
    created_at: str
    updated_at: str
    issue_url: str
    html_url: str


class PullData(TypedDict):
    number: int
    user: User
    title: str
    body: str | None
    state: str
    closed_at: str | None


def user(login: str) -> User:
    return {"login": login, "type": "Bot" if login.endswith("[bot]") else "User"}


class Refused(subprocess.CalledProcessError):
    def __init__(self) -> None:
        super().__init__(1, "gh")


class GitHub:
    """What the script asks GitHub for, and only that."""

    def __init__(self) -> None:
        self.now = START
        self.bot = BOT
        self.issues: dict[int, IssueData] = {}
        self.comments: list[CommentData] = []
        self.pulls: list[PullData] = []
        self.timelines: dict[int, list[dict[str, object]]] = {}
        self.maintainers = {"shaun"}
        self.not_assignable: set[str] = set()
        self.hand_too: str | None = None  # assigned by hand in the same moment
        self.fail_next: str | None = None  # the end of a path that fails once
        self.writes: list[tuple[str, str]] = []

    # What people do

    def issue(self, number: int, *labels: str, assignee: str | None = None) -> None:
        self.issues[number] = {
            "number": number,
            "state": "open",
            "labels": [{"name": label} for label in labels],
            "assignees": [],
        }
        self.timelines[number] = []
        if assignee:
            self.change("assigned", number, assignee, by="shaun")

    def at(self) -> str:
        return self.now.strftime("%Y-%m-%dT%H:%M:%SZ")

    def change(self, event: str, number: int, login: str, by: str) -> None:
        assignees = self.issues[number]["assignees"]
        if event == "assigned":
            assignees.append(user(login))
        else:
            assignees[:] = [
                one for one in assignees if one["login"].lower() != login.lower()
            ]
        self.timelines[number].append(
            {
                "event": event,
                "assignee": user(login),
                "actor": user(by),
                "created_at": self.at(),
            }
        )

    def write(self, number: int, login: str, body: str) -> CommentData:
        kind = "issues" if number in self.issues else "pull"
        comment: CommentData = {
            "id": 1000 + len(self.comments),
            "user": user(login),
            "body": body,
            "created_at": self.at(),
            "updated_at": self.at(),
            "issue_url": f"https://api.github.com/repos/{REPO}/issues/{number}",
            "html_url": f"https://github.com/{REPO}/{kind}/{number}#issuecomment-1",
        }
        self.comments.append(comment)
        return comment

    def pull(
        self, number: int, login: str, *, title: str = "fix: it", body: str = ""
    ) -> PullData:
        pull: PullData = {
            "number": number,
            "user": user(login),
            "title": title,
            "body": body,
            "state": "open",
            "closed_at": None,
        }
        self.pulls.append(pull)
        for issue in self.issues:
            if f"#{issue}" in body:
                self.timelines[issue].append(
                    {
                        "event": "cross-referenced",
                        "actor": user(login),
                        "created_at": self.at(),
                        "source": {
                            "issue": pull | {"pull_request": {"url": "https://…"}}
                        },
                    }
                )
        return pull

    def close(self, pull: PullData) -> None:
        pull["state"], pull["closed_at"] = "closed", self.at()
        for timeline in self.timelines.values():
            for item in timeline:
                if item["event"] == "cross-referenced":
                    source = cast("dict[str, PullData]", item["source"])["issue"]
                    if source["number"] == pull["number"]:
                        source["state"], source["closed_at"] = "closed", self.at()

    # What the script asks

    def gh(self, method: str, path: str, **fields: object) -> object:
        url = urlsplit(path)
        if method != "GET":
            self.writes.append((method, url.path))
        if self.fail_next and url.path.endswith(self.fail_next):
            self.fail_next = None
            raise Refused
        place = url.path.removeprefix(f"repos/{REPO}/")
        query = {key: value[0] for key, value in parse_qs(url.query).items()}
        # Always a copy, as from the network.
        return json.loads(json.dumps(self.answer(method, place, query, fields)))

    def answer(
        self,
        method: str,
        place: str,
        query: dict[str, str],
        fields: dict[str, object],
    ) -> object:
        match method, place.split("/"):
            case "GET", ["collaborators", login, "permission"]:
                return {"permission": "write" if login in self.maintainers else "read"}
            case "GET", ["issues"] if query["state"] == "closed":
                since = query["since"]
                return [
                    pull | {"pull_request": {"url": "https://…"}}
                    for pull in self.pulls
                    if (pull["closed_at"] or "") >= since
                ] + [{"number": 9002, "closed_at": self.at()}]
            case "GET", ["issues"]:
                asked = query["assignee"]
                return [
                    issue
                    for issue in self.issues.values()
                    if issue["state"] == query["state"]
                    and any(asked in ("*", one["login"]) for one in issue["assignees"])
                ] + [{"number": 9000, "pull_request": {"url": "https://…"}}]
            case "GET", ["pulls"]:
                return [pull for pull in self.pulls if pull["state"] == query["state"]]
            case "GET", ["issues", "comments"]:
                since = query["since"]
                return [one for one in self.comments if one["updated_at"] >= since]
            case "GET", ["issues", number]:
                return self.issues[int(number)]
            case "GET", ["issues", number, "timeline"]:
                written = [
                    one | {"event": "commented"}
                    for one in self.comments
                    if one["issue_url"].endswith(f"/{number}")
                ]
                return self.timelines[int(number)] + written
            case "POST", ["issues", number, "comments"]:
                return self.write(int(number), self.bot, str(fields["body"]))
            case "PATCH", ["issues", "comments", id_]:
                comment = next(one for one in self.comments if one["id"] == int(id_))
                comment["body"] = str(fields["body"])
                comment["updated_at"] = self.at()
                return comment
            case "POST" | "DELETE", ["issues", number, "assignees"]:
                [login] = cast("list[str]", fields["assignees"])
                if self.hand_too:
                    self.change("assigned", int(number), self.hand_too, by="shaun")
                    self.hand_too = None
                if method == "DELETE":
                    self.change("unassigned", int(number), login, by=self.bot)
                elif login not in self.not_assignable:
                    self.change("assigned", int(number), login, by=self.bot)
                return self.issues[int(number)]
            case _:
                raise AssertionError(f"the script may not ask for {method} {place}")

    # What the tests look at

    def run(self, comment: CommentData | None = None) -> None:
        """A run of the workflow: for a new comment, or the daily one. It only
        looks at first, and that has to find out whether the run will write."""
        before = len(self.writes)
        try:
            self.work(comment, only_look=True)
            found = False
        except take_an_issue.SomethingToDo:
            found = True
        assert len(self.writes) == before
        self.work(comment, only_look=False)
        assert (len(self.writes) > before) is found

    def work(self, comment: CommentData | None, *, only_look: bool) -> None:
        desk = take_an_issue.Desk(REPO, self.now, only_look=only_look)
        if comment is None:
            assert desk.look_after()
        else:
            number = int(comment["issue_url"].rsplit("/", 1)[1])
            desk.answer_commands(number, take_an_issue.Comment.read(comment))

    def comment(self, number: int, login: str, body: str) -> list[str]:
        """Somebody writes, and the workflow runs. Returns what the bot says to it."""
        before = len(self.said(number))
        self.run(self.write(number, login, body))
        return self.said(number)[before:]

    def pass_days(self, days: int) -> None:
        """The daily run, day after day, two hours later than the comments."""
        for _ in range(days):
            self.now += timedelta(days=1)
            self.run()

    def said(self, number: int) -> list[str]:
        """The bot's comments, without their hidden line."""
        return [
            one["body"].split("\n", 1)[1]
            for one in self.comments
            if take_an_issue.MARKER.match(one["body"])
            and one["issue_url"].endswith(f"/{number}")
        ]

    def has(self, number: int) -> list[str]:
        return [one["login"] for one in self.issues[number]["assignees"]]


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> GitHub:
    github = GitHub()
    monkeypatch.setattr(take_an_issue, "gh", github.gh)
    github.issue(1, "good first issue")
    return github


def mentioned(text: str) -> set[str]:
    """Whom GitHub tells about a comment: an @name outside of code."""
    return set(re.findall(r"@([\w-]+)", re.sub(r"`[^`]*`", "", text)))


@pytest.mark.parametrize("label", ["good first issue", "help wanted"])
def test_assign_gives_a_free_issue_to_who_asks(github: GitHub, label: str) -> None:
    github.issue(2, "audio", label)
    [answer] = github.comment(2, "ann", "/assign")
    assert github.has(2) == ["ann"]
    assert "It's yours, @ann" in answer
    assert "CONTRIBUTING.md" in answer
    assert "draft pull request" in answer
    assert "goes back to the list" in answer
    assert "`/unassign`" in answer
    assert mentioned(answer) == {"ann"}


@pytest.mark.parametrize(
    "body",
    [
        "/assign",
        "/Assign",
        "/ASSIGN  ",
        "/assign\r\n\r\nI would start with the tests.",
        "/assign\nplease",
        "/assign @ann",
        "/assign @ANN",
    ],
)
def test_the_command_is_alone_on_the_first_line(github: GitHub, body: str) -> None:
    github.comment(1, "ann", body)
    assert len(github.has(1)) == 1


@pytest.mark.parametrize(
    "body",
    [
        "",
        "I'd like this.\n/assign",
        "/assign me please",
        "/assign please @ann",
        "/assignment",
        "/a\u017f\u017fign",
        "> /assign",
        "`/assign`",
        "```\n/assign\n```",
        "    /assign",
        "<!--\n/assign\n-->",
        "/assign @ann; echo",
        "/assign @ann @bob",
        "/assign @renovate[bot]",
        "/assign @-x",
        "/assign $(id)",
    ],
)
def test_other_text_is_no_command(github: GitHub, body: str) -> None:
    assert github.comment(1, "ann", body) == []
    assert github.writes == []


def test_a_bot_gives_no_commands(github: GitHub) -> None:
    for bot in ("renovate[bot]", BOT):
        assert github.comment(1, bot, "/assign") == []
    assert github.has(1) == []


def test_a_command_counts_as_it_was_first_written(github: GitHub) -> None:
    # Edited into a command, while another comment starts the run.
    edited = github.write(1, "ann", "Nice!")
    edited["body"], edited["updated_at"] = "/assign", "2026-12-26T12:00:09Z"
    github.comment(1, "bob", "/unassign")
    github.run()
    assert github.has(1) == []

    # Edited after it was sent, before its run began.
    sent = github.write(1, "cy", "/assign")
    event = sent.copy()
    sent["body"], sent["updated_at"] = "Never mind", "2026-12-26T12:00:09Z"
    github.run(event)
    assert github.has(1) == ["cy"]


def test_somebody_has_it(github: GitHub) -> None:
    github.comment(1, "ann", "/assign")
    [answer] = github.comment(1, "bob", "/assign")
    assert github.has(1) == ["ann"]
    assert "**ann**" in answer
    assert FREE_LIST in answer
    assert mentioned(answer) == {"bob"}


def test_who_was_assigned_by_hand_has_it_too(github: GitHub) -> None:
    github.issue(2, "good first issue", assignee="ann")
    [answer] = github.comment(2, "bob", "/assign")
    assert "**ann**" in answer
    [answer] = github.comment(2, "ann", "/assign")
    assert "already with you" in answer
    assert github.has(2) == ["ann"]


def test_an_issue_without_the_label_needs_a_maintainer(github: GitHub) -> None:
    github.issue(2, "enhancement")
    [answer] = github.comment(2, "ann", "/assign")
    assert github.has(2) == []
    assert "maintainer has to agree" in answer
    assert "what you have in mind" in answer
    assert mentioned(answer) == {"ann"}


def test_two_at_once(github: GitHub) -> None:
    github.issue(2, "help wanted", assignee="ann")  # by hand counts too
    github.issue(3, "help wanted")
    github.comment(1, "ann", "/assign")
    [answer] = github.comment(3, "ann", "/assign")
    assert "2 issues" in answer
    assert github.has(3) == []

    github.issues[2]["state"] = "closed"
    [answer] = github.comment(3, "ann", "/assign")
    assert "It's yours" in answer


def test_nothing_on_a_closed_issue(github: GitHub) -> None:
    github.issues[1]["state"] = "closed"
    assert github.comment(1, "ann", "/assign") == []
    assert github.writes == []


def test_unassign_gives_it_back(github: GitHub) -> None:
    github.comment(1, "ann", "/assign")
    [answer] = github.comment(1, "ann", "/unassign")
    assert github.has(1) == []
    assert "stays open and is back in" in answer
    assert "take it again any time" in answer
    [answer] = github.comment(1, "ann", "/assign")
    assert "It's yours" in answer


def test_only_who_has_it_gives_it_back(github: GitHub) -> None:
    github.comment(1, "ann", "/assign")
    [answer] = github.comment(1, "bob", "/unassign")
    assert "isn't with you" in answer
    for command in ("/unassign @ann", "/assign @cy"):
        github.comment(1, "bob", command)
    assert "only maintainers" in github.said(1)[-1]
    assert mentioned(github.said(1)[-1]) == {"bob"}
    assert github.has(1) == ["ann"]


def test_maintainers_give_any_issue_to_anybody(github: GitHub) -> None:
    for number in (2, 3, 4):
        github.issue(number, "enhancement")
        [answer] = github.comment(number, "shaun", "/assign @ann")
        assert github.has(number) == ["ann"]
        assert mentioned(answer) == {"ann"}
    [answer] = github.comment(4, "shaun", "/unassign @Ann")
    assert mentioned(answer) <= {"Ann"}

    [answer] = github.comment(2, "shaun", "/assign @bob")
    assert "**ann**" in answer
    assert github.has(2) == ["ann"]

    github.issue(5)
    [answer] = github.comment(5, "shaun", "/assign")
    assert answer == "It's yours, @shaun, thank you!"


def test_github_refuses(github: GitHub) -> None:
    # It answers as if all were well, and leaves the name out.
    github.not_assignable = {"cy"}
    [answer] = github.comment(1, "shaun", "/assign @cy")
    assert "**cy**" in answer
    assert "wrote a comment here" in answer
    assert mentioned(answer) == {"shaun"}
    assert github.has(1) == []


def test_two_who_ask_in_the_same_second(github: GitHub) -> None:
    ann = github.write(1, "ann", "/assign")
    bob = github.write(1, "bob", "/assign")
    github.run(bob)  # GitHub promises no order
    github.run(ann)
    assert github.has(1) == ["ann"]
    assert [mentioned(answer) for answer in github.said(1)] == [{"ann"}, {"bob"}]


def test_a_maintainer_assigns_somebody_in_the_same_moment(github: GitHub) -> None:
    github.hand_too = "bob"
    [answer] = github.comment(1, "ann", "/assign")
    assert github.has(1) == ["bob"]
    assert "**bob**" in answer


def test_a_dropped_run_is_made_good(github: GitHub) -> None:
    github.issue(2, "help wanted")
    github.write(1, "ann", "/assign")
    github.comment(1, "bob", "/assign")
    assert github.has(1) == ["ann"]

    github.write(2, "cy", "/assign")
    github.write(9001, "cy", "/assign")  # a pull request
    github.run()
    assert github.has(2) == ["cy"]

    # Nobody gets an issue for something said long ago.
    github.issue(3, "help wanted")
    github.write(3, "dee", "/assign")
    github.now += timedelta(days=2, hours=1)
    github.run()
    assert github.has(3) == []


def test_missed_commands_are_answered_in_the_order_they_were_written(
    github: GitHub,
) -> None:
    for number in (5, 6):
        github.issue(number, "help wanted")
        github.comment(number, "ann", "/assign")
    github.write(6, "ann", "/unassign")
    github.write(1, "ann", "/assign")
    github.run()
    assert github.has(1) == ["ann"]
    assert github.has(6) == []


def test_a_command_written_after_a_change_by_hand_counts(github: GitHub) -> None:
    github.write(1, "ann", "/assign")  # no run answers it
    github.now += timedelta(minutes=1)
    github.change("assigned", 1, "ann", by="shaun")
    github.change("unassigned", 1, "ann", by="shaun")
    github.now += timedelta(minutes=1)
    [answer] = github.comment(1, "ann", "/assign")
    assert "It's yours" in answer
    assert github.has(1) == ["ann"]


@pytest.mark.parametrize("command", ["/assign", "/unassign"])
def test_what_a_maintainer_did_by_hand_since_then_stays(
    github: GitHub, command: str
) -> None:
    if command == "/unassign":
        github.comment(1, "ann", "/assign")
    github.now += timedelta(minutes=1)
    comment = github.write(1, "ann", command)
    github.fail_next = "/issues/1/comments"
    with pytest.raises(Refused):
        github.run(comment)
    github.now += timedelta(minutes=1)
    if command == "/assign":
        github.change("unassigned", 1, "ann", by="shaun")
    else:
        github.change("assigned", 1, "ann", by="shaun")
    before = github.has(1)
    github.run()
    assert github.has(1) == before


def test_a_repeated_run_says_nothing_twice(github: GitHub) -> None:
    github.comment(1, "ann", "/assign")
    github.comment(1, "bob", "/assign")
    before = len(github.writes)
    for comment in list(github.comments):
        github.run(comment)
    github.run()
    assert len(github.writes) == before


@pytest.mark.parametrize(
    ("command", "says", "has"),
    [("/assign", "It's yours", ["ann"]), ("/unassign", "Thank you", [])],
)
def test_a_run_that_ended_halfway(
    github: GitHub, command: str, says: str, has: list[str]
) -> None:
    if command == "/unassign":
        github.comment(1, "ann", "/assign")
    github.now += timedelta(minutes=1)
    comment = github.write(1, "ann", command)
    github.fail_next = "/issues/1/comments"
    with pytest.raises(Refused):
        github.run(comment)
    github.run(comment)
    assert says in github.said(1)[-1]
    assert github.has(1) == has


def test_a_flood_of_commands_gets_few_answers(github: GitHub) -> None:
    github.comment(1, "ann", "/assign")
    for _ in range(30):
        github.comment(1, "bob", "/assign")
    assert len(github.said(1)) == 2

    flood = [github.write(1, "cy", "/assign") for _ in range(30)]
    before = len(github.writes)
    for comment in flood:
        github.run(comment)
    assert len(github.said(1)) == 3
    assert len(github.writes) == before + 1

    # Back and forth, and on many issues.
    github.comment(1, "ann", "/unassign")
    for _ in range(10):
        github.comment(1, "dee", "/assign")
        github.comment(1, "dee", "/unassign")
    for number in range(100, 120):
        github.issue(number)
        github.comment(number, "dee", "/assign")
    to_dee = [
        text
        for number in github.issues
        for text in github.said(number)
        if "@dee" in text
    ]
    assert len(to_dee) == take_an_issue.ANSWERS_A_DAY

    # Somebody else isn't held up by it.
    github.issue(200, "help wanted")
    github.comment(200, "eve", "/assign")
    assert github.has(200) == ["eve"]


def test_a_reminder_after_3_days_and_free_after_7(github: GitHub) -> None:
    github.comment(1, "ann", "/assign")
    github.now += timedelta(hours=-1)  # the daily run comes an hour earlier
    github.pass_days(3)
    assert len(github.said(1)) == 1
    github.pass_days(1)
    [_, reminder] = github.said(1)
    assert "are you still on this one?" in reminder
    assert "take it again any time" in reminder
    assert mentioned(reminder) == {"ann"}
    github.pass_days(3)
    assert len(github.said(1)) == 2
    assert github.has(1) == ["ann"]
    github.pass_days(1)
    [_, _, freed] = github.said(1)
    assert github.has(1) == []
    assert "back in" in freed
    assert FREE_LIST in freed
    assert "take it again any time" in freed
    github.pass_days(10)
    assert len(github.said(1)) == 3

    [answer] = github.comment(1, "ann", "/assign")
    assert "It's yours" in answer
    github.pass_days(8)
    assert len(github.said(1)) == 6


def test_a_freed_issue_stays_open_with_its_labels(github: GitHub) -> None:
    """The owner: "Don't close the issue, unassign it and return it to the pool"."""
    github.issue(2, "good first issue", "audio")
    github.comment(2, "ann", "/assign")
    github.pass_days(8)
    assert github.has(2) == []
    assert github.issues[2]["state"] == "open"
    assert github.issues[2]["labels"] == [
        {"name": "good first issue"},
        {"name": "audio"},
    ]
    [answer] = github.comment(2, "bob", "/assign")  # at once, and anybody
    assert "It's yours, @bob" in answer

    # Nothing it writes could close an issue or change a label.
    allowed = r"(POST|DELETE) .*/issues/\d+/assignees|POST .*/issues/\d+/comments|PATCH .*/issues/comments/\d+"
    assert {" ".join(write) for write in github.writes}
    for method, path in github.writes:
        assert re.fullmatch(allowed, f"{method} {path}")
    writers = re.findall(r'(?:gh|write)\(\s*"(\w+)"', SCRIPT.read_text("utf-8"))
    assert sorted(set(writers)) == ["DELETE", "GET", "PATCH", "POST"]
    assert "gh issue" not in WORKFLOW.read_text("utf-8")


@pytest.mark.parametrize("days_before", [0, 4, 7])
def test_what_the_bot_did_under_its_first_name_counts(
    github: GitHub, days_before: int
) -> None:
    """The issue was taken, and its reminder written, before LedFx Helper came."""
    github.bot = BOT_UNTIL_2026
    github.comment(1, "ann", "/assign")
    github.pass_days(days_before)
    github.bot = BOT
    github.pass_days(8 - days_before)
    [_, reminder, freed] = github.said(1)
    assert "are you still on this one?" in reminder
    assert "I took your name off" in freed
    assert github.has(1) == []


def test_an_answer_under_its_first_name_is_not_given_again(github: GitHub) -> None:
    github.comment(1, "ann", "/assign")
    github.bot = BOT_UNTIL_2026
    comment = github.write(1, "bob", "/assign")
    github.run(comment)
    github.bot = BOT
    before = len(github.writes)
    github.run(comment)
    github.run()
    assert len(github.writes) == before
    # The assignment is the bot's own too: nobody settled this by hand.
    github.now += timedelta(minutes=1)
    [answer] = github.comment(1, "ann", "/unassign")
    assert "Thank you for saying so" in answer


def test_a_comment_starts_the_clock_anew(github: GitHub) -> None:
    github.comment(1, "ann", "/assign")
    github.pass_days(4)
    assert len(github.said(1)) == 2
    github.write(1, "bob", "How is it going?")  # not hers
    github.write(1, "ann", "Still on it")
    github.pass_days(2)
    assert len(github.said(1)) == 2
    github.pass_days(1)
    assert len(github.said(1)) == 3
    github.pass_days(3)
    assert github.has(1) == ["ann"]
    github.pass_days(1)
    assert github.has(1) == []


@pytest.mark.parametrize(
    "pull",
    [
        {"body": "Closes #1"},
        {"title": "fix: it (#1)"},
        {"body": f"See https://github.com/{REPO}/issues/1."},
    ],
)
def test_an_open_pull_request_stops_the_clock(
    github: GitHub, pull: dict[str, str]
) -> None:
    github.comment(1, "ann", "/assign")
    github.pull(50, "ann", **pull)
    github.pass_days(40)
    assert github.has(1) == ["ann"]
    assert len(github.said(1)) == 1


@pytest.mark.parametrize("pull", [{"body": "Closes #1"}, {"title": "fix: it (#1)"}])
def test_a_closed_pull_request_starts_the_clock_anew(
    github: GitHub, pull: dict[str, str]
) -> None:
    github.comment(1, "ann", "/assign")
    opened = github.pull(50, "ann", **pull)
    github.pass_days(20)
    github.close(opened)
    github.pass_days(2)
    assert len(github.said(1)) == 1
    github.pass_days(1)
    assert len(github.said(1)) == 2


def test_other_pull_requests_do_not_count(github: GitHub) -> None:
    github.comment(1, "ann", "/assign")
    github.pull(50, "ann", title="fix: something else (#12)")
    github.pull(51, "bob", body="Not #1")
    github.pass_days(8)
    assert github.has(1) == []


def test_assigned_by_hand_stays(github: GitHub) -> None:
    github.issue(2, "good first issue", assignee="ann")
    # Taken with the command first, and then given by a maintainer.
    github.comment(1, "bob", "/assign")
    github.change("unassigned", 1, "bob", by="shaun")
    github.change("assigned", 1, "bob", by="shaun")
    github.pass_days(30)
    assert github.has(2) == ["ann"]
    assert github.said(2) == []
    assert github.has(1) == ["bob"]
    assert len(github.said(1)) == 1


def test_maintainers_keep_what_they_took(github: GitHub) -> None:
    github.comment(1, "shaun", "/assign")
    github.pass_days(30)
    assert github.has(1) == ["shaun"]
    assert len(github.said(1)) == 1


def test_nobody_is_freed_without_time_to_answer(github: GitHub) -> None:
    github.comment(1, "ann", "/assign")
    github.now += timedelta(days=20)  # the daily run didn't come
    github.run()
    assert "are you still on this one?" in github.said(1)[-1]
    github.pass_days(2)
    assert github.has(1) == ["ann"]
    github.pass_days(1)
    assert github.has(1) == []


def test_a_deleted_comment_does_not_stop_the_clock(github: GitHub) -> None:
    github.comment(1, "ann", "/assign")
    github.comments = [one for one in github.comments if one["user"]["login"] == BOT]
    github.pass_days(4)
    assert "are you still on this one?" in github.said(1)[-1]
    github.pass_days(4)
    assert github.has(1) == []


def test_the_clock_runs_for_who_never_wrote_there(github: GitHub) -> None:
    github.issue(2, "enhancement")
    github.comment(2, "shaun", "/assign @ann")
    github.pass_days(4)
    assert "are you still on this one?" in github.said(2)[-1]
    github.pass_days(4)
    assert github.has(2) == []
    assert "back in" not in github.said(2)[-1]  # it has no label for the list
    assert "The issue stays open" in github.said(2)[-1]


def test_one_issue_that_fails_never_holds_up_the_others(
    github: GitHub,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    for number, login in ((2, "bob"), (3, "cy")):
        github.issue(number, "help wanted")
        github.comment(number, login, "/assign")
    github.comment(1, "ann", "/assign")
    github.now += timedelta(days=3)
    github.write(1, "dee", "/unassign")
    github.write(3, "eve", "/unassign")
    # What nobody thought of, in both halves of the daily run.
    github.timelines[1].append({"event": "assigned"})

    assert not take_an_issue.Desk(REPO, github.now).look_after()

    assert len(github.said(1)) == 1
    assert "are you still on this one?" in github.said(2)[-1]
    assert "isn't with you" in github.said(3)[-2]
    assert "are you still on this one?" in github.said(3)[-1]
    assert capsys.readouterr().out.count("::error::#1: KeyError") == 2
    assert caplog.text.count("Traceback") == 2

    # The run is red.
    def went_wrong(_: object) -> bool:
        return False

    monkeypatch.setattr(take_an_issue.Desk, "look_after", went_wrong)
    monkeypatch.setenv("REPO", REPO)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    assert take_an_issue.main() == 1


def test_a_daily_run_that_ended_halfway_frees_later(github: GitHub) -> None:
    github.issue(2, "help wanted")
    github.comment(1, "ann", "/assign")
    github.comment(2, "bob", "/assign")
    github.pass_days(6)
    github.now += timedelta(days=1)
    github.fail_next = "/issues/1/assignees"
    assert not take_an_issue.Desk(REPO, github.now).look_after()
    assert github.has(1) == ["ann"]
    assert github.has(2) == []  # one that fails doesn't hold up the others
    github.pass_days(1)
    assert github.has(1) == []
    assert len(github.said(1)) == 3


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in is a shell script")
def test_it_asks_gh_and_reads_the_event_from_its_file(tmp_path: Path) -> None:
    log = tmp_path / "log"
    gh = tmp_path / "gh"
    issue = (
        '{"number":7,"state":"open","labels":[{"name":"help wanted"}],"assignees":[%s]}'
    )
    ann = '{"login":"ann","type":"User"}'
    gh.write_text(
        "#!/bin/sh\n"
        f'printf "%s|" "$@" >> {log}\n'
        f'case "$*" in *--input*) cat >> {log};; esac\n'
        f"echo >> {log}\n"
        'case "$3 $4" in\n'
        f"  'GET '*/permission) echo '[{{\"permission\":\"read\"}}]';;\n"
        f"  'GET '*/issues/7) echo '[{issue % ''}]';;\n"
        f"  'POST '*/assignees) echo '{issue % ann}';;\n"
        "  'GET '*) echo '[[],[]]';;\n"
        "  *) echo '{}';;\n"
        "esac\n"
    )
    gh.chmod(0o755)
    at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    event = tmp_path / "event.json"
    comment = {
        "id": 5,
        "user": user("ann"),
        "body": "/assign\n$(touch x)" + "\U0001f600" * 65000,
        "created_at": at,
        "updated_at": at,
    }
    event.write_text(json.dumps({"issue": {"number": 7}, "comment": comment}))
    output = tmp_path / "output"
    env = os.environ | {
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "REPO": REPO,
        "GITHUB_EVENT_NAME": "issue_comment",
        "GITHUB_EVENT_PATH": str(event),
        "GITHUB_OUTPUT": str(output),
    }
    look = [sys.executable, SCRIPT, "--look"]
    subprocess.run(look, cwd=tmp_path, env=env, check=True)
    assert output.read_text() == "found=true\n"
    asked = log.read_text().splitlines()
    assert asked
    assert all(line.startswith("api|--method|GET|") for line in asked)

    subprocess.run([sys.executable, SCRIPT], cwd=tmp_path, env=env, check=True)
    assert output.read_text() == "found=true\n"
    asked = log.read_text().splitlines()
    assign = f'api|--method|POST|repos/{REPO}/issues/7/assignees|--input|-|{{"assignees": ["ann"]}}'
    assert assign in asked
    assert any(
        "/issues/7/timeline?per_page=100|--paginate|--slurp|" in a for a in asked
    )
    assert "It's yours, @ann" in "\n".join(asked)

    # Nothing to answer: no token is made.
    output.unlink()
    comment["body"] = "/assign please"
    event.write_text(json.dumps({"issue": {"number": 7}, "comment": comment}))
    subprocess.run(look, cwd=tmp_path, env=env, check=True)
    assert not output.exists()


def test_the_workflow_gives_strangers_nothing_to_hold() -> None:
    text = WORKFLOW.read_text("utf-8")
    config = yaml.load(text, Loader=yaml.BaseLoader)
    assert config["permissions"] == {}
    assert config["on"]["issue_comment"] == {"types": ["created"]}
    [job] = config["jobs"].values()
    # What the job itself has can only read. LedFx Helper's token writes.
    assert job["permissions"] == {"issues": "read", "pull-requests": "read"}
    assert job["concurrency"] == {
        "group": "take-an-issue",
        "cancel-in-progress": "false",
        "queue": "max",
    }
    checkout, look, mint, run = job["steps"]
    assert checkout["uses"].startswith("actions/checkout@")
    assert checkout["with"]["persist-credentials"] == "false"
    assert checkout["with"]["ref"] == "${{ github.event.repository.default_branch }}"
    assert look["run"] == "python3 .github/scripts/take_an_issue.py --look"
    assert look["env"] == {
        "GH_TOKEN": "${{ github.token }}",
        "REPO": "${{ github.repository }}",
    }
    assert mint["if"] == run["if"] == f"steps.{look['id']}.outputs.found == 'true'"
    assert {key: mint["with"][key] for key in mint["with"] if "permission" in key} == {
        "permission-issues": "write",
        "permission-pull-requests": "read",
    }
    assert run["run"] == "python3 .github/scripts/take_an_issue.py"
    assert run["env"] == {
        "GH_TOKEN": f"${{{{ steps.{mint['id']}.outputs.token }}}}",
        "REPO": "${{ github.repository }}",
    }


def test_contributing_says_what_the_script_does() -> None:
    text = (ROOT / "CONTRIBUTING.md").read_text("utf-8")
    desk = take_an_issue.Desk(REPO, START)
    assert desk.free_ones in text
    assert f"After {take_an_issue.REMIND_AFTER.days} days without a word" in text
    assert f"After {take_an_issue.FREE_AFTER.days} days your name goes off" in text
    assert "goes back to the list, and you can take it again any time" in text
    assert take_an_issue.AT_MOST == 2
    assert "You can have two at a time" in text

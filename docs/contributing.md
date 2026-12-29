# Contributing to LedFx

Thank you for helping. LedFx is made by volunteers, and pull requests are welcome: for the code, the
[web page](https://github.com/LedFx/LedFx/blob/main/ui/README.md) or [these pages](README.md).

[Development setup](developer/developer.md) gets LedFx running from its code. Everybody here follows the
[Code of Conduct](https://github.com/LedFx/LedFx/blob/main/CODE_OF_CONDUCT.md). Found a problem and don't
want to mend it yourself? [Report it](howto/report.md), or, if somebody could do harm with it,
[privately](https://github.com/LedFx/LedFx/security/advisories/new).

## Before you start

- Looking for something to do? [CONTRIBUTING.md](https://github.com/LedFx/LedFx/blob/main/CONTRIBUTING.md)
  has the list of free issues, and how to take one with `/assign`.
- Open an issue first, unless the change is small and plainly right. You can also ask in
  [#dev_chat on Discord](https://discord.com/channels/469985374052286474/775680769066401813).
- Put fixes that belong together in one pull request, rather than many tiny ones.
- You can have two pull requests open at a time, drafts included. GitHub refuses a third until one is merged
  or closed. Regular contributors have no such limit.
- Leave out changes of whitespace or looks alone, unless they are part of something larger.
- Never bring in hidden or bidirectional Unicode characters.

## Open a pull request

1. [Fork LedFx](https://github.com/LedFx/LedFx/fork), and push a branch to your fork.
2. Add tests for a fix, or for something that behaves differently. Then
   [run the checks](developer/developer.md#check-your-change).
3. Give the pull request a title that starts with its kind: `fix: ...`, `feat: ...` or `docs: ...`, for
   example `fix(audio): hear a sound card that comes back`. It becomes the commit on main, and `feat` and
   `fix` go into the release notes. A check refuses other titles. The rest are `perf`, `revert`,
   `refactor`, `test`, `build`, `ci`, `chore` and `style`.
4. Say in the text:
   - how you found the problem,
   - how somebody else can see it,
   - why the change is needed or better.

On a pull request from a fork, a bot may push a commit that puts the formatting right and renews the files
that are [made from the code](developer/developer.md#check-your-change). When all is well,
a maintainer puts it into [the merge queue](developer/developer.md#the-merge-queue).

## Small changes, and AI

Reviews take the maintainers' time, so **LedFx reserves the right to merge low-effort or trivial pull
requests in batches**. Commits may then be squashed, put in another order or combined, and **your name may
not be on the commit in the end**. This is meant for:

- changes of typos or formatting only
- small edits of comments or docstrings
- very small fixes on their own, without more context
- changes that make no real difference to what LedFx does, how fast it is or how it is used

The reason is that many projects, LedFx among them, get large numbers of trivial pull requests that are
there to make a profile look good, or to win trust for doing harm later. A substantive contribution is
always reviewed on its own merits, and credited.

Are you a person who is just getting started with git? Say so in the pull request or on Discord: you are
welcome here.

Code made with AI is fine too, as a tool that helps you do good work, and not as a way to send many
changes that others have to sort out. Say in the pull request that you used it, and understand what you
send.

By opening a pull request you agree to these guidelines.

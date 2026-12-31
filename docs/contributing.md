# Contributing to LedFx

Thank you for helping. LedFx is made by volunteers, and pull requests are welcome: for the code, the
[web page](https://github.com/LedFx/LedFx/blob/main/ui/README.md) or [these pages](README.md).

[Development setup](developer/developer.md) shows how to run LedFx from its code. Everybody here follows the
[Code of Conduct](https://github.com/LedFx/LedFx/blob/main/CODE_OF_CONDUCT.md). Found a problem and don't
want to fix it yourself? [Report it](howto/report.md), or report it
[privately](https://github.com/LedFx/LedFx/security/advisories/new) if somebody could do harm with it.

## Before you start

- Looking for something to do? [CONTRIBUTING.md](https://github.com/LedFx/LedFx/blob/main/CONTRIBUTING.md)
  lists the issues that nobody has taken yet, and how to take one with `/assign`.
- Open an issue first, unless the change is small and clearly right. You can also ask in
  [#dev_chat on Discord](https://discord.com/channels/469985374052286474/775680769066401813).
- Put fixes that belong together in one pull request, rather than many tiny ones.
- You can have two pull requests open at a time, drafts included. GitHub refuses a third until one is merged
  or closed. Regular contributors have no such limit.
- Don't send changes that only touch whitespace or appearance, unless they're part of something larger.
- Never add hidden or bidirectional Unicode characters.

## Open a pull request

1. [Fork LedFx](https://github.com/LedFx/LedFx/fork), and push a branch to your fork.
2. Add tests for a fix, or for something that behaves differently. Then
   [run the checks](developer/developer.md#check-your-change).
3. Give the pull request a title that starts with its kind: `fix: ...`, `feat: ...` or `docs: ...`, for
   example `fix(audio): hear a sound card that comes back`. It becomes the commit message on main, and `feat`, `fix`,
   `perf` and `revert` go into the release notes. A check rejects other titles. The other kinds are `perf`, `revert`,
   `refactor`, `test`, `build`, `ci`, `chore` and `style`.
4. In the description, explain:
   - how you found the problem,
   - how somebody else can see it,
   - why the change is needed or better.

On a pull request from a fork, a bot may push a commit that fixes the formatting and regenerates the files
that are [made from the code](developer/developer.md#check-your-change). When everything is ready,
a maintainer adds it to [the merge queue](developer/developer.md#the-merge-queue).

## Small changes, and AI

Reviews take the maintainers' time, so **LedFx reserves the right to merge low-effort or trivial pull
requests in batches**. Commits may then be squashed, reordered or combined, and **your name may
not be on the commit in the end**. This is meant for:

- typo or formatting fixes only
- small edits to comments or docstrings
- very small fixes on their own, without more context
- changes that make no real difference to what LedFx does, how fast it is or how it is used

The reason is that many projects, LedFx among them, get large numbers of trivial pull requests that only
exist to make a profile look good, or to build trust in order to do harm later. A substantive contribution is
always reviewed on its own merits, and credited.

Just getting started with git? Say so in the pull request or on Discord: you're welcome here.

Code written with AI is fine too, as long as AI is a tool that helps you do good work, not a way to send
lots of changes that others have to sort out. Say in the pull request that you used it, and make sure you
understand what you send.

By opening a pull request you agree to these guidelines.

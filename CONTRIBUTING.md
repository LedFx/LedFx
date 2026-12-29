# Contributing to LedFx

Thank you for helping! LedFx is made by volunteers, and you are welcome here, also if this is your first pull request.

## Find something, and take it

1. Look through [the list of free ones](https://github.com/LedFx/LedFx/issues?q=is%3Aissue+is%3Aopen+no%3Aassignee+label%3A%22good+first+issue%22%2C%22help+wanted%22): open issues with the label "good first issue" or "help wanted" that nobody has. Do you have an idea of your own? Write it in the issue, or [open one](https://github.com/LedFx/LedFx/issues/new/choose), and wait for a maintainer to agree.
2. Write `/assign` as a comment on the issue, alone on the first line. If it is free, it's yours at once. You can have two at a time.
3. Open a draft pull request early, with the number of the issue in its text. You can have two open at a time, drafts included: more than that GitHub refuses, so that we can keep up with reading them. While it is open, the issue stays yours, however long our review takes. When you mark it ready for review, the checks run once more.

Without a pull request, a comment now and then is enough. After 3 days without a word you get one reminder. After 7 days your name goes off the issue. The issue stays open and goes back to the list, and you can take it again any time. Do you want to give it back sooner? Write `/unassign`.

Issues that a maintainer assigned by hand have no such clock.

## Set up, and test

- [Development setup](docs/developer/developer.md) gets LedFx running from its code, and [Check your change](docs/developer/developer.md#check-your-change) has the tests.
- [The web page's README](ui/README.md) is for changes in `ui/`.
- [How to open a pull request](docs/contributing.md#open-a-pull-request) says what its title and text need.

## Files that a tool writes

The API's documents, the list of all texts, the web page's types and a few others are made from the code. On a pull request from your fork a bot renews them for you, and commits them to your branch. Run `git pull` before you go on.

Do you want to do it yourself? One command writes all of them, on Linux or in WSL, with [Node.js](docs/developer/developer.md#get-ledfx-running). Commit what it changes:

```console
$ uv run --locked --python 3.12 --all-extras --dev python tools/generated_files.py
```

If one is out of date, the check OpenAPI spec, Web UI, Test or Lint (prek) is red.

Did you change the limits, the default or the name of a setting? Then tests with "golden" or "snapshot" in their name fail. They hold what other programs get from API v1, and nothing renews them by itself. Say in the pull request why that has to change, and a maintainer helps you.

## Good to know

- AI tools are fine. Say in the pull request that you used one, and understand what you send: you will be asked about it.
- Did you find a security problem? Please don't open an issue: [SECURITY.md](SECURITY.md) says how to report it privately.
- Everybody here follows the [Code of Conduct](CODE_OF_CONDUCT.md).
- Are you stuck? Ask in the issue, or in [#dev_chat on Discord](https://discord.com/channels/469985374052286474/775680769066401813).

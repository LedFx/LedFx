# Contributing to LedFx

Thank you for helping! LedFx is made by volunteers, and you're welcome here, even if this is your first pull request.

## Find something, and take it

1. Look through [the list of free ones](https://github.com/LedFx/LedFx/issues?q=is%3Aissue+is%3Aopen+no%3Aassignee+label%3A%22good+first+issue%22%2C%22help+wanted%22): open issues labeled "good first issue" or "help wanted" that nobody has taken. Have an idea of your own? Write it in the issue, or [open one](https://github.com/LedFx/LedFx/issues/new/choose), and wait for a maintainer to agree.
2. Comment `/assign` on the issue, by itself on the first line. If it's free, it's yours straight away. You can have two at a time.
3. Open a draft pull request early, with the issue number in its description. You can have two open at a time, drafts included: GitHub refuses any more, so that we can keep up with reviewing them. While it's open, the issue stays yours, however long our review takes. When you mark it ready for review, the checks run again.

Until you open a pull request, a comment now and then is enough. After 3 days without a word, you get one reminder. After 7 days your name goes off the issue. The issue stays open and goes back to the list, and you can take it again any time. Want to give it back sooner? Write `/unassign`.

Issues that a maintainer assigned by hand have no time limit.

## Set up, and test

- [Development setup](docs/developer/developer.md) shows how to run LedFx from its code, and [Check your change](docs/developer/developer.md#check-your-change) explains the tests.
- [The web page's README](ui/README.md) is for changes in `ui/`.
- [How to open a pull request](docs/contributing.md#open-a-pull-request) explains what its title and description need.

## Files that a tool writes

The API documents, the list of all texts, the web page's types and a few other files are generated from the code. On a pull request from your fork, a bot regenerates them and commits them to your branch. Run `git pull` before you continue.

Want to do it yourself? One command regenerates all of them on Linux or in WSL, with [Node.js](docs/developer/developer.md#get-ledfx-running). Commit what it changes:

```console
$ uv run --locked --python 3.14 --all-extras --dev python tools/generated_files.py
```

If one is out of date, the OpenAPI spec, Web UI, Test or Lint (prek) check fails.

If you changed the limits, the default or the name of a setting, tests with "golden" or "snapshot" in their name fail. They record what other programs get from API v1, and nothing updates them automatically. Explain in the pull request why that has to change, and a maintainer will help you.

## Good to know

- AI tools are fine. Say in the pull request that you used one, and make sure you understand what you send: you'll be asked about it.
- Did you find a security problem? Please don't open an issue: [SECURITY.md](SECURITY.md) says how to report it privately.
- Everybody here follows the [Code of Conduct](CODE_OF_CONDUCT.md).
- Stuck? Ask in the issue, or in [#dev_chat on Discord](https://discord.com/channels/469985374052286474/775680769066401813).

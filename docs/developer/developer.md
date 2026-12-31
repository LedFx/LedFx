# Development setup

From nothing to a LedFx that runs your change. These steps were tried on a fresh Ubuntu 24.04 and
26.04.

## Get LedFx running

1. Install [git](https://git-scm.com/) and [uv](https://docs.astral.sh/uv/getting-started/installation/).
   uv gets the right Python by itself.
2. On Ubuntu and Debian, install a compiler, PortAudio and jq. Two of LedFx's packages for Linux are
   built on your computer, and some tests use jq.

   ```console
   $ sudo apt install build-essential libportaudio2 jq
   ```

3. Get the code, and install what it needs:

   ```console
   $ git clone https://github.com/LedFx/LedFx.git
   $ cd LedFx
   $ uv sync --python 3.12 --all-extras --dev
   ```

   LedFx runs on Python 3.11 to 3.15. To try another one, put its number in place of 3.12.

4. Build the web page. You need Node.js 24.2 or newer:

   ```console
   $ cd ui
   $ npm ci
   $ npm run build
   $ cd ..
   ```

   Without this step LedFx runs too, but `/` only says how to build the page.

5. Start LedFx, and open <http://localhost:8888>:

   ```console
   $ uv run ledfx -c debug_config
   ```

   `-c` names the folder for its settings, and git ignores one with this name. Without `-c`, LedFx takes
   the settings of the LedFx you use every day. If that one is running, add `-p 8887` for another port.
   `uv run ledfx --help` lists the other options.

### On Windows

LedFx hears what the computer plays with its own PortAudio, which it loads in place of the one of the
sounddevice package. It is `loopback/portaudio-binaries/libportaudio64bit.dll`: PortAudio from
[commit c1214824](https://github.com/PortAudio/portaudio/commit/c1214824ab5b8e2229654aa737e7435782fd56d9),
without changes to its code. CI compiles the same commit for the Windows app and setup.

## Check your change

```console
$ uv run pytest -n auto --dist loadfile
$ uv run prek run --all-files
```

The first runs the tests, the second the checks of CI's lint job, among them ruff and the types.
`uv run pytest tests/test_ids.py` runs one file. `uv run prek install` makes git run the checks
before each commit.

The tests stay on your machine and off its audio devices: LedFx hears fake inputs, and a test that
tries to reach another machine or a real audio device fails.

Test what LedFx does, not the words it uses. Nobody should have to change a test because they changed a
sentence, a title, a help text or a line of the log. So check the key of a sentence
([Sentences for people](messages.md)), or the type of an error and the field it is about. In the log, check
that there is a warning, not what it says.

Some files are made from the code: the API's documents, the catalogue of texts, the web page's types and
schemas, and pyrefly's list of old errors. After you change a setting, a text or a route, write them all, on
Linux (WSL works) and with Node.js:

```console
$ uv run --locked --python 3.12 --all-extras --dev python tools/generated_files.py
```

On a pull request from a fork, a bot does that and commits the result. The sections below say what each file
is for. What `tests/` records of API v1 has no part in it: a change there is for a person to look at.

Then [open a pull request](../contributing.md#open-a-pull-request).

## The merge queue

A pull request with green checks isn't merged at once. **Merge when ready** (or
`gh pr merge`) puts it into the merge queue. GitHub then puts it on top of main
and of the pull requests ahead of it, and runs `CI passed` and `Conventional PR
title` on the result. If both are green, that very commit becomes main. If one
fails, the pull request leaves the queue and says why on its page. Mend it, or put
it back if the failure had nothing to do with it.

- You don't have to update your branch when main moves on. The queue tests it with
  the newest main.
- GitHub refuses a push to a branch in the queue. Choose **Remove from queue** on
  the pull request first.
- A stack goes in as a whole with `gh stack merge`, and lands as a whole. The queue
  runs once for each of its layers.
- [The queue's page](https://github.com/LedFx/LedFx/queue/main) shows what waits.

What runs where is in [the release docs](release_automation.md#before-merging-the-release-pr).

## The web page

LedFx serves its web page, from `ui/`, at `/`. `npm run build` in `ui/` writes it to `ledfx/web/`, which is
not in the repository. Build it before `docker build` or `uv build` too: they take what is there.
`pip install git+https://…` comes without it.

To work on the page, run `npm run dev` in `ui/`. It starts a LedFx of its own with dummy lights, and
shows each change at once. More is in [the web UI's README](https://github.com/LedFx/LedFx/blob/main/ui/README.md).

Two environment variables are for tests:

- `LEDFX_WEB_PAGE` names another folder with a built page.
- `LEDFX_TRANSLATIONS` names a folder with more languages. LedFx reads its `*.json` files beside
  [its own](translations.md) when a client first asks for a language. One that LedFx has too comes from
  that folder, but English is always LedFx's.

## The v2 OpenAPI spec

Before you add or rename a route, read [how API v2 is designed](api_design.md).

`openapi/ledfx-v2.json` is the committed contract of `/api/v2`, built from the
route table. Regenerate it whenever you change a v2 route or model, on Linux
(WSL works) with Python 3.12 and every extra, as [above](#get-ledfx-running). The CI
`openapi` job checks it there:

``` console
$ uv run ledfx --dump-openapi openapi/ledfx-v2.json
```

Anywhere else, optional plugins may be missing and the file would lose their
schemas. To run the drift check locally:

``` console
$ LEDFX_CANONICAL_SPEC=1 uv run pytest tests/api_v2/test_committed_spec.py
```

The web page in `ui/` has its types and a copy of the schemas from there. Renew
them in the same pull request, or its `Web UI` job fails:

``` console
$ cd ui
$ npm ci
$ npm run api:pull
```

Changes within v2 must be [additive](api_design.md#after-300): new routes, new optional
request fields, new response fields and values. CI runs `oasdiff breaking` against the base
branch's copy, and only a PR labelled `api-break` skips that check. A changed setting of an
effect, a device or an integration is no break of the API, but the check can't tell: it needs
the label too.

Request schemas are closed (unknown fields are a 422). Response schemas are
open, and the spec says so: clients must ignore unknown response fields, which
is what makes a new response field additive.

Request bodies show no `default`: openapi-typescript would make its client send
every setting that has one. The spec builder leaves them out, and the spec lint
refuses one. `GET /api/v2/schemas` has the defaults of plugins' settings and of
LedFx's own config. The defaults of a command, such as a one-shot's `ramp_ms`,
are in its request model in `ledfx/api/v2/models/`.

New branches in a response union (for example a new effect or device type) are
additive, and so are new values of an enum in a response: `.oasdiff.yaml` and
`openapi/oasdiff-levels.txt` lower those five oasdiff checks to INFO. Clients must handle plugin types they do not know; every
response union has an `UnknownPlugin` branch for them.

`info.version` is the contract version, `API_VERSION` in
`ledfx/api/v2/core/app.py`, not the LedFx release. It stays 2.0.0 until LedFx
3.0.0 is released, additions included. After that, bump it by hand when the
contract changes (minor for additions, major for a break), then regenerate the
spec. It does not change on a release.

The websocket has a document of its own, `openapi/ledfx-v2-asyncapi.json`
(AsyncAPI 3.1), built from the message handlers in `ledfx/api/v2/live/`. No
plugin has a part in it, so it is the same in every environment, and the normal
tests check it. After you change a message, write it and the tables in
`docs/api_v2.md` again:

``` console
$ uv run ledfx --dump-asyncapi openapi/ledfx-v2-asyncapi.json
$ uv run python -m tests.api_v2.live_message_tables
```

The rules are the same as for the routes: what a client sends is closed, what
LedFx sends is open, and changes are additive. Nothing compares the document
with the base branch's copy, so read its diff.

The API reference at `/api/v2/docs` serves a vendored Scalar bundle from
`ledfx/api/v2/docs/`. Renovate bumps `SCALAR_VERSION`; the `scalar-vendored`
hook rebuilds the bundle, its checksum, the licence and the `?v=` in
`docs.html`, and autofix commits that to the Renovate PR. To update by hand,
edit `SCALAR_VERSION` and run `uv run python tools/update_scalar.py --sync`,
or pass a version: `uv run python tools/update_scalar.py 1.73.0`. The tool
verifies the download against the npm registry's `dist.integrity`. Renovate
does not automerge Scalar bumps, because the bundle runs on the LedFx origin,
and each bump adds about 1.4 MB of compressed git history (the bundle is
4.8 MB), so bump when you need something, not weekly.

## Home Assistant

LedFx has [an integration for Home Assistant](https://github.com/LedFx/home-assistant-integration), which
uses API v2. On Linux, this says whether your branch breaks it, in about a minute:

```console
$ git clone https://github.com/LedFx/home-assistant-integration ../home-assistant-integration
$ ../home-assistant-integration/scripts/try-ledfx .
```

Home Assistant's test kit then controls lights, scenes and presets of your LedFx, starts every effect, and
follows what changes. That LedFx runs without a network, so it reaches none of your lights, and it hears no
microphone. With `-k preset` after it, only the tests with that word in their name run.

CI does the same when a pull request changes API v2 or what lights do, and before each merge. It takes the
newest release of the integration, so when CI fails, people's Home Assistant would too. Until the first
release it takes one commit of its `main`.

## Other repositories

- [ledfx-senders](https://github.com/LedFx/ledfx-senders) sends the packets to the lights. It is written
  in Rust, and LedFx installs it ready-made: on a platform without such a file the installation fails,
  rather than start a Rust build.
- [ledfx-tools](https://github.com/LedFx/ledfx-tools) measures how fast LedFx is, without lights. Use it
  before and after a change that is about speed, and put a short comparison in the pull request, not the
  output.

## Useful tools

### Visual Studio Code

The repository has settings for it in `.vscode/`: LedFx to run and debug in several ways, also with a
throwaway config (**LedFx (Temp Config)**), the tests, and the task
[Build and Open Docs](../README.md#build-them).

### Teleplot

[Teleplot](https://github.com/nesnes/teleplot) draws numbers from a running program as graphs. Install its
extension for Visual Studio Code, then send it a value from anywhere in LedFx:

```python
from ledfx.utils import Teleplot

Teleplot.send(f"my_var_name:{my_var_value}")
```

![A simple graph from audio volume](../_static/developer/teleplot.png)

Take such lines out again before you open a pull request.

An effect with **Show the frame rate** on, under **Advanced**, sends some graphs by itself, a value each
second:

| Graph | What it shows |
|---|---|
| `<virtual_id>_avg_ms` | How long the effect took to draw a frame, on average |
| `flush_<virtual_id>` | How long a frame took to go to the devices, on average |
| `<virtual_id>_MB` | How much memory LedFx holds (its RSS). Only from the effect **Pixels** |

Memory grows while pictures load, and should then stay level. If it still climbs after hours, something
leaks. `tests/configs/hammer_test.json` has playlists for such a test, which change the effects all the
time.

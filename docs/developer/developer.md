# Development Setup

## Backend Development

:::: note
::: title
Note
:::

LedFx now uses [aubio-ledfx](https://pypi.org/project/aubio-ledfx/) which is hosted in pypi with full wheels, therefore it is no longer necessary to build from source. This removes many risks, and makes the LedFx development experience far simpler.
::::

### Common Steps

1. Install [python](https://www.python.org/downloads/) version 3.11 through 3.14. 3.12 is the current preferred python release for general development.
:::: note
::: title
Note
:::

Python versions outside this range (e.g., 3.15+) are explicitly unsupported and may cause non-deterministic failures.
::::
2. Install [git](https://git-scm.com/).

3. Install [uv](https://docs.astral.sh/uv/getting-started/installation/)
    - We suggest using the standalone installer to make updates easier while uv is rapidly changing


4. Clone the main branch from the LedFx Github repository:

    ```console
    $ git clone https://github.com/LedFx/LedFx.git
    ```

5. Using uv, create a virtual environment, install all dependencies, and launch ledfx:

    ```console
    $ cd LedFx
    $ uv run ledfx
    ```

    uv can be used to launch ledfx at any time against the established venv.

### Sender dependency

LedFx uses the `ledfx-senders` Python package, maintained independently in
[LedFx/ledfx-senders](https://github.com/LedFx/ledfx-senders). Install the project
normally with uv to consume compatible prebuilt wheels. Rust development and
sender package builds belong to that separate repository. LedFx's uv configuration
requires a sender wheel; an unsupported platform fails installation instead of
starting a Rust source build.

### Performance measurements

Reusable whole-application benchmarks and profiling tools live in
[LedFx/ledfx-tools](https://github.com/LedFx/ledfx-tools). They select an explicit
LedFx checkout and Python environment, run synthetic effects with loopback output,
and validate DDP traffic and websocket pixels without physical hardware. Use that
repository's documented before/after commands when measuring a change.

Store measurement output outside this source tree and include a concise comparison
in the pull request description. Sender implementation benchmarks and native build
tooling belong in [LedFx/ledfx-senders](https://github.com/LedFx/ledfx-senders).

### Windows Specific Steps

:::: note
::: title
Note
:::

Do not install python from the Windows Store - it will not work with these instructions.
::::

:::: note
::: title
Note
:::

It is no longer necessary to install Build Tools for Visual Studio!
::::

1. Enable audio loopback which is default for a user install, but needs a manual step for dev builds, by calling once

    ``` console
    $ uv run ledfx-loopback-install
    ```

    This replaces the PortAudio of the sounddevice package by `loopback/libportaudio64bit.dll`. That is PortAudio from [commit c1214824](https://github.com/PortAudio/portaudio/commit/c1214824ab5b8e2229654aa737e7435782fd56d9), without changes to its code. The Windows builds in CI compile the same commit.

### Linux Specific Steps {#linux-dev}

:::: note
::: title
Note
:::

This assumes an apt based system such as ubuntu. If your system uses another package manager you should be able use it to get the required packages.
::::

Install system dependencies via `apt install`:

```console
$ sudo apt install libatlas3-base \
      portaudio19-dev \
      pulseaudio \
      cmake
```

### macOS Specific Steps {#macos-dev}

No additional steps required.

------------------------------------------------------------------------

### Local pytest

There are a collection of system level tests run as a test clamp around the rest api's.

These are run as part of the CI actions when raising a PR and must run clean green before a PR is merged.

To run these local and / or develop more tests, launch the suite of tests with uv which will ensure dependencies are installed

``` console
$ uv run pytest -vv
```

The tests stay on your machine and off its audio devices: LedFx hears fake inputs, and a test that tries to reach another machine or a real audio device fails.

### The merge queue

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

### The v2 OpenAPI spec

Before you add or rename a route, read [how API v2 is designed](api_design.md).

`openapi/ledfx-v2.json` is the committed contract of `/api/v2`, built from the
route table. Regenerate it whenever you change a v2 route or model, on Linux
with Python 3.12 and every extra installed. That is the environment the CI
`openapi` job checks it in (WSL works):

``` console
$ uv sync --all-extras --dev
$ uv run ledfx --dump-openapi openapi/ledfx-v2.json
```

Anywhere else, optional plugins may be missing and the file would lose their
schemas. To run the drift check locally:

``` console
$ LEDFX_CANONICAL_SPEC=1 uv run pytest tests/api_v2/test_committed_spec.py
```

The web page in `ui/` has its types and a copy of the schemas from there. Renew
them in the same pull request, or its `Web UI` job fails. You need Node, see
`ui/README.md`:

``` console
$ cd ui
$ npm ci
$ npm run api:pull
```

Changes within v2 must be additive: new routes, new optional request fields,
new response fields. CI runs `oasdiff breaking` against the base branch's copy,
and only a PR labelled `api-break` skips that check.

Request schemas are closed (unknown fields are a 422). Response schemas are
open, and the spec says so: clients must ignore unknown response fields, which
is what makes a new response field additive.

Request bodies show no `default`: openapi-typescript would make its client send
every setting that has one. The spec builder leaves them out, and the spec lint
refuses one. `GET /api/v2/schemas` has the defaults of plugins' settings and of
LedFx's own config. The defaults of a command, such as a one-shot's `ramp_ms`,
are in its request model in `ledfx/api/v2/models/`.

New branches in a response union (for example a new effect or device type) are
additive: `.oasdiff.yaml` and `openapi/oasdiff-levels.txt` lower those four
oasdiff checks to INFO. Clients must handle plugin types they do not know; every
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
and each bump adds about 1.25 MB of compressed git history (the bundle is
4.4 MB), so bump when you need something, not weekly.

## Web Page

LedFx serves its web page at `/`. Its source is in `ui/`, not the page as it is served, so build it in a
checkout, with Node.js 24.2 or newer, and start LedFx again:

``` console
$ cd ui
$ npm ci
$ npm run build
```

This writes `ledfx/web/`. Without it, LedFx says at `/` how to build it. Build it before `docker build`
or `uv build` too: they take what is there. `pip install git+https://…` comes without it.
`LEDFX_WEB_PAGE` names another folder with a built page. More is in `ui/README.md`.

`LEDFX_TRANSLATIONS` names a folder with more languages, for tests: LedFx reads its `*.json` files
beside [its own](translations.md) when a client first asks for a language. One that LedFx has too
comes from that folder, but English is always LedFx's.

The page of LedFx 2 is [LedFx-Frontend-v2](https://github.com/YeonV/LedFx-Frontend-v2), a project of its
own. LedFx 3.0.0 no longer brings it along. API v1, which it and other clients use, stays.

------------------------------------------------------------------------

## Document Development

See the [Documents Development](../README.md) for more information.

## How it works

Well enough for discussional purposes. This diagram specifically
illustrates audio reactive effects, temporal are similar but have their
own thread loop independant of audio framing.

![Do you want to buy a bridge?](../_static/developer/main_loop.png)

## Useful Tools

### VSCode extensions

For backend development, vscode is the IDE of choice.

There are many extensions that are of use to developers, including but
not limited to

-   Github Copilot
-   Github Pull Requests
-   autoDocsting
-   GitLens
-   Prettier
-   Pylance
-   Python
-   Python Debugger
-   Tasks
-   Teleplot

### Tasks

A simple extension to run tasks from the vscode taskbar at the bottom of
the window.

[Tasks by
actboy168](https://marketplace.visualstudio.com/items?itemName=actboy168.tasks)

Currently only the Build and Open Docs task is exposed. This task will
install dependancies, build the docs and open in your browser, all with
a single click!

![Build and Open Docs, do it!](../_static/developer/taskbar.png)

### Teleplot

Teleplot is a great tool for visualizing data in real time, that can be
the graphing equivalent of print()

It is used during development to quickly graph, and then thrown away, do
not submit teleplot code to the main branch.

General documentation along with rich examples is at [Teleplot
Github](https://github.com/nesnes/teleplot)

A helper Class has been added to the LedFx codebase to make it easier to
use, and is available at ledfx/utils.py

simply import the class and use it as follows

``` python
from ledfx.utils import Teleplot

Teleplot.send(f"my_var_name:{my_var_value}")
```

![A simple graph from audio volume](../_static/developer/teleplot.png)

#### Teleplot built-ins

There are two Teleplot use cases built into LedFx

1) Any effect with Advanced / Diag enabled, which generates the Logging and front end diagnostic dialog for frame render performance will also generate a Teleplot graph with a naming convention of <virtual_id>_avg_ms. So it is easy to track render performance through time, with a method that is default off for all users.

![noscene_avg_ms](../_static/developer/noscene_avg_ms.png)

2) The Pixels effect additionally has a unique Teleplot enabled under the same switch to generate a graph of real-time physical RAM usage in total by LedFx in MB.

This is done via a call to process.memory_info().rss

RSS (Resident Set Size) - the portion of the process's memory that is held in physical RAM.

It includes:

Code/text segment - the compiled program code
Heap - dynamically allocated memory (numpy arrays, effect objects, etc.)
Stack - function call stacks and local variables
Shared libraries - loaded into memory (numpy, PIL, etc.)

It can be used to monitor for memory leaks at runtime under aggressive testing.

Here is such a graph running the **2d Hammer** playlist from the test config, hammer_test.json

It is expected that memory use spike on asset load, then will grow but stabilise under such conditions.

It is easy to see even slow leaks by running for large time periods under pressure test, and has been used to resolve all apparent under playlist 1d and 2d exhaustive testing.

The Teleplot naming convention will be <virtual_id>_MB

![Everytime I learn something new I forget something else](../_static/developer/memlog_MB.png)

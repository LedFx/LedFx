# Instructions for coding agents

LedFx is a real-time LED visualization system syncing audio input to networked LED devices (WLED, ESP8266/ESP32, E1.31, etc.).

## Before you start

- Take the issue first, with the comment `/assign`: [CONTRIBUTING.md](CONTRIBUTING.md#find-something-and-take-it).
- Prove the fault before you mend it. The issue can be wrong; if you can't see the fault, say so at the top of your pull request.
- Change workflows, dependencies and lockfiles only if the issue asks for it.
- Run the checks, and renew the files that are made from the code: [Check your change](docs/developer/developer.md#check-your-change).
- What the pull request's title and text need, and that you say AI was used: [Open a pull request](docs/contributing.md#open-a-pull-request) and [Small changes, and AI](docs/contributing.md#small-changes-and-ai).
- Did you find a security problem? Report it as [SECURITY.md](SECURITY.md) says, never in an issue.

## Commands

**CRITICAL**: Always use `uv run`. Never use bare `python`, `pip`, or `pytest`.

[Developer setup](docs/developer/developer.md) has the commands for a new checkout, the tests and the lint. Beside them:

- Type checking alone: `uv run python tools/pyrefly_check.py` (strict; includes tests). For
    typed callbacks, use annotated `def` functions; use concrete event classes where
    APIs require `Event`.
- Scripts: `uv run python ...`
- Packages: `uv sync`, `uv add` (not `pip install`)

## Key Structure

```
ledfx/
├── api/          # API v1: REST endpoints (one RestEndpoint class per file)
│   └── v2/       # API v2: typed routes and models. New work goes here
├── configuration/ # The config models, their store and migrations
├── devices/      # Device drivers (WLED, E1.31, DDP, ArtNet, Serial, OpenRGB)
├── effects/      # 50+ effect implementations
├── integrations/ # External service integrations
├── color.py      # Color utilities
├── core.py       # App orchestrator
├── utils.py      # BaseRegistry (base for all effects/devices)
└── virtuals.py   # Virtual LED strip management
```

Read before you change these parts:

- The event loop, threads, locks, or blocking work: [threading_model.md](docs/developer/threading_model.md)
- API v2 and its committed OpenAPI spec: [developer.md](docs/developer/developer.md#the-v2-openapi-spec) and [api_v2.md](docs/api_v2.md)

The `tests/test_*_boundary.py` tests keep the parts of LedFx apart. They say which code may write the config, start effects or use the core. If one fails, ask the manager that owns the state instead. A new file goes into the folder of its topic, not into `ledfx/` itself: `tests/test_folder_boundary.py`.

## Effect Pattern

All effects inherit from `Effect` (extends `BaseRegistry`). Modify `self.pixels` in `render()`.

Config is a nested pydantic model that extends the parent's `Config`, bound with `TypedConfig`; read values as `self.config.<field>`. Of the core (`self._ledfx`), an effect uses only what `EffectHost` in `ledfx/plugin_host.py` offers.

```python
from pydantic import Field

from ledfx.configuration.fields import CoercedFloat
from ledfx.configuration.plugin import TypedConfig


class MyEffect(Effect):
    NAME = "My Effect"

    class Config(Effect.Config):
        speed: CoercedFloat = Field(1.0, description="Speed", ge=0.1, le=10.0)

    config = TypedConfig(Config)

    def render(self):
        speed = self.config.speed  # modify self.pixels
```

## Device Pattern

A device opens an output, an object with `send()` and `close()`. LedFx decides when it is opened, sends the frames and closes it; `flush()` is final. What to implement depends on the base class:

- `NativePacketDevice` (UDP packets from led-protocols): `_make_sender()`
- `NetworkedDevice` (anything else with an address): `_connect_to()`
- `AddressLookupDevice` (one that may do without an address, such as E1.31 with multicast): `_address()`, `_address_settings()`, `_connect_to()` and `_connect_without_address()`
- `SerialDevice`: `_make_output()`
- `Device`: `_connect()`

The docstring of `Device` in `ledfx/devices/__init__.py` describes the other hooks and the errors to raise. A device doesn't get the core but a `DeviceContext` (`ledfx/devices/context.py`).

## REST API Standards

New routes go into API v2: a typed handler in `ledfx/api/v2/routes/`, its models in `ledfx/api/v2/models/`. The rest of this section is about v1.

**CRITICAL**: Each file directly in `ledfx/api/` must have at most ONE `RestEndpoint` class (RegistryLoader auto-discovery). For multiple related endpoints, create separate files (e.g., `cache_images.py` + `cache_images_refresh.py`).

Answer with the helper methods, not with `web.json_response()` (a few older handlers still do):
- `await self.request_success(type, message, data=None)` — with snackbar feedback
- `await self.bare_request_success(data)` — no snackbar
- `await self.invalid_request(message, type="error")` — returns HTTP 200 with `status:"failed"`
- `await self.json_decode_error()` — in `except JSONDecodeError`

## Code Standards

- **Imports**: Always at top of file; no inline/local imports except for circular dependency avoidance.
- **Paths**: Use what the module already uses. That is `os.path` in most of `ledfx/`, and `pathlib` in some modules, the tests and the tools. Don't change one to the other in passing.
- **Logging**: `_LOGGER.warning()` for client errors; `_LOGGER.error()` for system errors only, as each one can send a [crash report](docs/developer/crash_reports.md).
- **NumPy**: Vectorized operations for pixel manipulation; protect shared state with `self.lock`. LedFx holds it already while `render()` runs, and it isn't reentrant.
- **Tests**: Test what LedFx does, not its words: a changed sentence, title, help text or log line must need no change in a test. Check a sentence's key (`tests/test_utilities/sentences.py`), an error's type or field, and how many lines a logger logged at a level (`tests/test_utilities/logged.py`).
- **Formatting**: ruff defaults (format + default rule set, 88 columns) plus no f-strings in logging calls (G004) and no blocking calls in coroutines (some ASYNC rules), run through prek. Existing violations carry `# noqa`; PRs from forks and from Renovate are auto-fixed by autofix.ci.

## Debugging Libraries

**CRITICAL**: Never assume a library is broken. Before concluding a bug exists:
1. `uv pip show <package>` — check metadata and docs URL
2. Read its README: the text at the end of `METADATA` in the package's `.dist-info` folder, beside the package
3. Test the exact documented example first
4. Compare your data types/shapes to documented API (e.g., float32 vs float64, array axis order)

Only after exhausting the above: create a minimal repro and file an issue.
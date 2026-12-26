# Copilot Instructions for LedFx

LedFx is a real-time LED visualization system syncing audio input to networked LED devices (WLED, ESP8266/ESP32, E1.31, etc.).

## Commands

**CRITICAL**: Always use `uv run`. Never use bare `python`, `pip`, or `pytest`.

Once in a new checkout: `uv sync --python 3.12 --all-extras --dev`. Without `--dev` there is no pytest and no prek.

- Tests: `uv run pytest ...`
- Type checking: `uv run python tools/pyrefly_check.py` (strict; includes tests). For
    typed callbacks, use annotated `def` functions; use concrete event classes where
    APIs require `Event`.
- Scripts: `uv run python ...`
- Linting: `uv run prek run --all-files` (every check of CI's lint job, ruff and Pyrefly among them; `uv run prek install -f` adds it as a git hook, replacing an old pre-commit hook)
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

- The event loop, threads, locks, or blocking work: [threading_model.md](../docs/developer/threading_model.md)
- API v2 and its committed OpenAPI spec: [developer.md](../docs/developer/developer.md#the-v2-openapi-spec) and [api_v2.md](../docs/api_v2.md)

The `tests/test_*_boundary.py` tests keep the parts of LedFx apart. They say which code may write the config, start effects or use the core. If one fails, ask the manager that owns the state instead.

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

All devices inherit from `BaseRegistry`. Implement `flush()` for data transmission. Base classes: `Device`, `NetworkedDevice`, `NativePacketDevice`, `SerialDevice`. A device doesn't get the core but a `DeviceContext` (`ledfx/devices/context.py`).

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
- **Logging**: `_LOGGER.warning()` for client errors; `_LOGGER.error()` for system errors only (avoid Sentry noise).
- **NumPy**: Vectorized operations for pixel manipulation; protect shared state with `self.lock`.
- **Formatting**: ruff defaults (format + default rule set, 88 columns) plus G004, run through prek. Existing violations carry `# noqa`; PRs from forks and from Renovate are auto-fixed by autofix.ci.

## Security Testing

For input validation tests (paths, URLs), cover: path traversal (`../`, encoded variants, null bytes), URL injection, reserved filenames (CON, PRN, NUL), SSRF (loopback, private networks).

## Debugging Libraries

**CRITICAL**: Never assume a library is broken. Before concluding a bug exists:
1. `uv pip show <package>` — check metadata and docs URL
2. Read README in `.venv/Lib/site-packages/<package>*.dist-info/`
3. Test the exact documented example first
4. Compare your data types/shapes to documented API (e.g., float32 vs float64, array axis order)

Only after exhausting the above: create a minimal repro and file an issue.
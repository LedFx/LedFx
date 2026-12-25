# Document Development

The docs are in the folder `docs`, mostly in Markdown. [Read the Docs](https://docs.ledfx.app/)
builds them again after each change on `main`.

## Build them

You need [uv](https://docs.astral.sh/uv/getting-started/installation/), and Python 3.11 to 3.14. In
the folder with `pyproject.toml`:

``` console
$ uv run --group docs sphinx-build -a docs docs/build
```

Then open `docs/build/index.html`. The build should end without a warning.

In VS Code, the task **Build and Open Docs** does the same: press Ctrl+Shift+P, choose **Tasks: Run
Task**, then the task.

## Good to know

- A new page needs a place in `index.rst`, in `devices/index_devices.rst` or in
  `effects/index_effects.rst`.
- LedFx, its release notes and other sites link to these pages. Don't rename or move one.
- Write links between pages as relative ones, such as `../guide/effects.md`: they work on GitHub too.
- `npm run screenshots` in `ui/` renews the pictures in `docs/_static/guide`. It needs ffmpeg for
  the moving one, `lights.webp`, which the README shows as well.

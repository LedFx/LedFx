# The new web UI

Svelte 5, TypeScript, Tailwind CSS 4 and shadcn-svelte. LedFx serves it at `/`. The one before it, in `ledfx_frontend/`, is at `/classic/`.

It has lights, effects, presets, scenes, playlists, color pads, sound, devices, integrations, settings and the log. It speaks API v2 only.

![A light](docs/screenshots/light-matrix-dark.jpg)

## Run it

You need Node.js 24.2 or newer, and LedFx's own packages in `.venv` in the folder above: see [Development setup](https://docs.ledfx.app/en/latest/developer/developer.html). On Windows, do it in WSL: the scripts here look for Python where Linux and macOS have it.

```sh
npm ci
npm run dev                                   # with a throwaway LedFx and dummy lights
LEDFX_URL=http://ledfx.local:8888 npm run dev  # with your own LedFx: this controls its lights
```

The dev server refuses to search the network for devices, because what it finds is somebody's. Adding a device by its address does work, so give the throwaway LedFx no real one.

## Check it

| Command               | What it does                                                                                                                                                                                      |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `npm run verify`      | API types, format, lint, svelte-check, unit tests                                                                                                                                                 |
| `npm run e2e`         | Builds, and tests it in a browser against a real LedFx. Linux only: it runs in a network namespace without a network. `E2E_BROWSER="Desktop Firefox"` or `"Desktop Safari"` tries another browser |
| `npm run texts`       | Compiles `messages/`, for an editor that marks a new text as unknown                                                                                                                              |
| `npm run screenshots` | Renews `docs/screenshots/`, and the pictures of the guides. Needs ffmpeg                                                                                                                          |

The browser tests and the screenshots need a browser once: `npx playwright install chromium`, and `firefox` or `webkit` for the others.

Whatever starts a LedFx starts the one around this folder, or the checkout that `LEDFX_DIR` names. Except for `npm run dev` it runs in a namespace without a network, so on Linux only. Ubuntu 24.04 allows that after `sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0`.

## Follow LedFx

| Command                    | When                                                                                                 |
| -------------------------- | ---------------------------------------------------------------------------------------------------- |
| `npm run api:types`        | LedFx's specs in `openapi/` changed: its API, or the messages of its websocket                       |
| `npm run api:pull`         | The settings of something changed. Review the diff in `api/`, which the unit tests of the forms read |
| `npm run effects:pictures` | An effect, or a ready-made one to start from, was added or looks different                           |
| `npm run bench:previews`   | How the previews are read or drawn changed. Wants a quiet machine                                    |

## Where things are

| Folder                           | What it holds                                                                            |
| -------------------------------- | ---------------------------------------------------------------------------------------- |
| `src/pages`                      | One file per page                                                                        |
| `src/lib/api`                    | Every request and message. `generated/` is never edited by hand                          |
| `src/lib/schema`                 | JSON Schema to form fields                                                               |
| `src/lib/components/schema-form` | The form, and one control per kind of field                                              |
| `messages`                       | Every text the app shows. How to write one: [docs/design.md](docs/design.md), section 11 |
| `src/lib/state`                  | The store, and edits on their way to LedFx                                               |
| `src/lib/components/ui`          | shadcn-svelte's components                                                               |

**Two rules.** Never make an id, take one apart or show one. Never test for a certain effect or device type in a component: if one needs special
treatment, its schema has to say so.

## Try it in LedFx

`npm run build` writes `ledfx/web/`, in the folder above. Start LedFx again, and it serves that. To serve it from a LedFx in another folder, set `LEDFX_WEB_PAGE` to the
path of this one's `ledfx/web`.

To try it with real services, such as Home Assistant, QLC+ and WLED: see the [test bed](../testbed/README.md).

The design is in [docs/design.md](docs/design.md).

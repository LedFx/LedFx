# Document Development

The docs are in the folder `docs`, mostly in Markdown. [Read the Docs](https://docs.ledfx.app/)
builds them again after each change on `main`.

## Build them

You need [git](https://git-scm.com/) and [uv](https://docs.astral.sh/uv/getting-started/installation/),
and nothing else: LedFx itself isn't installed for this.

``` console
$ git clone https://github.com/LedFx/LedFx.git
$ cd LedFx
$ uv run --isolated --only-group docs sphinx-build -a docs docs/build
```

The docs need Python 3.13 or newer. uv gets one if you have none, and with `--isolated` the environment
in which you run LedFx stays as it is.

Then open `docs/build/index.html`. The build should end without a warning.

In VS Code, the task **Build and Open Docs** does this too: press Ctrl+Shift+P, choose **Tasks: Run
Task**, then the task.

## Good to know

- A new page needs a place in `index.rst`, in `devices/index_devices.rst` or in
  `effects/index_effects.rst`.
- LedFx, its release notes and other sites link to these pages. Don't rename or move one.
- Write links between pages as relative ones, such as `../guide/effects.md`: they work on GitHub too.
- `npm run screenshots` in `ui/` renews the pictures in `docs/_static/guide`, and those of the preview in
  `docs/_static/effects`. It needs ffmpeg for the moving ones. The README shows `lights.webp` as well.

## How we write

These pages are for somebody who bought their first LED strip, and has never seen LedFx. Only those
under **API** and **For developers** are for programmers.

- **Say what to do, then why.** Steps are numbered, with one thing to do in each. Try them in a
  LedFx of your own before you write them down.
- **Every claim has a source:** the code, a run, or the maker's own page. Link to it if a reader may
  doubt it. What nobody can confirm doesn't belong here, and no guess or opinion does. If nobody
  has tried something with a real device, say so.
- **A fact stands on one page.** The others link to it.
- **Name things as LedFx's page does,** in bold: **Add a device**, not `devices` or "the plus
  button". Its words are in [Names and help of settings](developer/setting_texts.md). A light is a
  *light*, not a virtual. Names of settings in `config.json` are for the API pages.
- **Leave out what the page shows beside a setting,** such as its range and what it starts with.
- **Write for today.** No "now supports", "currently" or "coming soon". What a version changed is in
  its release notes.
- **Short sentences and plain words,** also for those who learned English later. No jokes, and no
  "I". It is "color", and always "LedFx".

A page about trouble starts from **what you see**, in the words that somebody would search for, and
then says **what to do**, the quickest and most likely thing first. Why it happens comes last, if
it helps. Before a step that deletes something, say what is lost and how to keep a copy.

Never ask for `config.json` in public: it can hold passwords. Ask for the file from **Export…**
instead, without its passwords and keys.

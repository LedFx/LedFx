# Work on the docs

The docs are in the `docs` folder, mostly in Markdown. [Read the Docs](https://docs.ledfx.app/)
rebuilds them after each change on `main`.

## Build them

You need [git](https://git-scm.com/) and [uv](https://docs.astral.sh/uv/getting-started/installation/),
and nothing else: you don't need to install LedFx itself.

``` console
$ git clone https://github.com/LedFx/LedFx.git
$ cd LedFx
$ uv run --isolated --only-group docs sphinx-build -a docs docs/build
```

The docs need Python 3.13 or newer. uv downloads one if you don't have it, and `--isolated` leaves the
environment you run LedFx in untouched.

Then open `docs/build/index.html`. The build should finish without warnings.

In VS Code, the task **Build and Open Docs** does this too: press Ctrl+Shift+P, choose **Tasks: Run
Task**, then the task.

## Good to know

- A new page needs an entry in `index.rst`, in `devices/index_devices.rst` or in
  `effects/index_effects.rst`.
- LedFx, its release notes and other sites link to these pages. If you rename or move one, put a page in
  `docs/_moved` that leads from its old address to the new one, like those already there.
- Use relative links between pages, such as `../guide/effects.md`: they work on GitHub too.
- `npm run screenshots` in `ui/` regenerates the pictures in `docs/_static/guide`, and the preview pictures in
  `docs/_static/effects`. It needs ffmpeg for the animated ones. The README also shows `lights.webp`.

## How we write

These pages are for someone who has just bought their first LED strip and has never seen LedFx. Only
the pages under **API** and **For developers** are for programmers.

- **Say what to do, then why.** Number the steps, with one action in each. Try them in your own
  LedFx before you write them down.
- **Every claim needs a source:** the code, a run, or the maker's own page. Link to it if a reader might
  doubt it. Anything nobody can confirm doesn't belong here, and neither do guesses or opinions. If nobody
  has tried something with a real device, say so.
- **Each fact lives on one page.** The others link to it.
- **Use the names that LedFx's page uses,** in bold: **Add a device**, not `devices` or "the plus
  button". Its wording is in [Names and help of settings](setting_texts.md). A light is a
  *light*, not a virtual. Setting names from `config.json` belong on the API pages.
- **Leave out what the page shows beside a setting,** such as its range and its starting value.
- **Write for today.** No "now supports", "currently" or "coming soon". What changed in a version belongs
  in its release notes.
- **Short sentences and plain words,** so that people who learned English later can follow too. No
  jokes, and no "I". Write "color", and always "LedFx".

A troubleshooting page starts from **what you see**, in the words that someone would search for, and
then says **what to do**, the quickest and most likely fix first. Why it happens comes last, if
it helps. Before a step that deletes something, say what is lost and how to keep a copy.

Never ask for `config.json` in public: it can contain passwords. Ask for the file from **Export…**
instead, exported without passwords and keys.

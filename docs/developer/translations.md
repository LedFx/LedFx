# LedFx in other languages

LedFx writes its texts in English. A client can show them in another language, in two
ways:

- **What arises**, such as a refusal or what is wrong with a device, has a key and its
  values beside the English ([Sentences for people](messages.md)).
- **What is always there**, the titles, help and choices of the settings, stands in the
  schemas. Nobody writes a key for them.

## The catalogue

`ledfx/translations/en.json` has every text of both kinds, and the names of the built-in
colors, by key. A tool makes it from the code and the schemas. After you change a text, make
it again:

```shell
uv run --isolated --locked --python 3.12 --all-extras --dev python -m tests.catalogue
```

Run it on Linux: with these options it has every plugin, as CI has. If you forget it, the
CI job **OpenAPI spec** fails and names the command. The same test is skipped on your
computer, unless `LEDFX_CANONICAL_SPEC=1` is set. After a merge that touched `en.json`,
conflict or not, run it again rather than mend the file by hand.

A text of a setting gets its key from the setting: `schemas_speed_title`,
`schemas_speed_help`, `schemas_mode_choice_add`. Settings of the same name often have the
same text, and share the key. Where some types have another one, theirs has the type in
its key: `schemas_effect_soap2d_speed_help`.

The names of effects, devices and integrations, and of the presets that come with LedFx,
are the same in every language, so that guides fit. They are not in the catalogue. The
groups of effects are, as `schemas_category_matrix`.

What a person or an extension wrote is never translated, even if LedFx has a setting of
the same name with the same text. A setting that an extension takes over from one of
LedFx's effects is.

## A language

A language is a file beside the English one, such as `de.json`, and its tag in
`locales` of `project.inlang/settings.json` there, English first and then by the alphabet. It
needs its `language_name`, such as "Deutsch", by which people choose it. Of the others it can
have as few as it likes: what is missing shows in English. If it is the only one of its kind,
such as `pt-BR`, everyone who asks for Portuguese gets it. A file that LedFx can't read is left
out, and so is a single text that isn't as it should be. The log says so.

The files are in the [inlang message format](https://inlang.com/m/reootnfj/plugin-inlang-messageFormat),
as those of the web page. They can be edited by hand, or in the browser with
[Fink](https://fink.inlang.com/), which pushes the changes to a branch for a pull request.

Values stay as they are, in braces. A sentence with a number in it can have the plural
forms that the language has:

```json
"too_many_pictures": [{
    "declarations": ["input most", "local form = most: plural"],
    "selectors": ["form"],
    "match": {
        "form=one": "Ein Effekt kann nur ein Bild haben",
        "form=other": "Ein Effekt kann höchstens {most} Bilder haben"
    }
}]
```

When an English text changes, the tool takes its translations out, and they show in English
until somebody translates them again. It can't know that of a translation which was made
from the old text on another branch and is merged later: look at those by hand.

`tests/test_catalogue.py` holds that each language has only keys that LedFx has, the same
values as the English, and plural forms that exist in it. It knows the forms of some languages:
another one needs its line in `PLURAL_CATEGORIES` there.

# Sentences for people

LedFx tells people things: why it refused a request, why a device is offline, what
is wrong with a setting. It says them in English. Along with the English, API v2 sends
a key, which says which sentence it is, and the values in it. A client in another
language looks the key up in its own texts, and shows the English if it doesn't know
the key.

## Writing one

Write the sentence where it is needed, as a `Message`:

```python
from ledfx.messages import Message

raise Conflict(Message("light_not_active", '"{name}" is not active', name=virtual.name))
```

- Say what went wrong, then what to do about it: "LedFx can't reach this WLED. Check that
  it's switched on." Don't blame the reader, and don't put "Error:" in front.
  [Write plain English](setting_texts.md#write-plain-english) has the rest.
- The first argument is the key, the second the English. Write both out in full, never
  as a variable or an f-string: tests and tools read them in the code.
- Anything that varies is a value: `{name}` in the English, and `name=…` after it. A
  value is a text, a number, or true or false.
- `Message` works wherever LedFx accepts a sentence: in the errors of
  `ledfx/errors.py`, in a `Trouble`, as `told=` of an output's error, and
  wherever a parameter, a field or a result has the type `Told`. Give a new one
  that type too.
- In a validator, raise `BadValue(Message(…))`, not a `ValueError` with a text. The key is
  then the `type` of the refused field in v2's answer.
- To pass on what another error said, take its `told`, not its `detail` or
  `str()`: these only have the English.
- A sentence that is said in several places is a `Sentence`, written once and
  called with its values. `NotFound` and `UnknownId` have theirs in
  `ledfx/errors.py`, by kind: a new kind needs a line there.

API v1 and the log only have English, and sometimes different words from v2: they're in
`with_ids` of a `LedFxError` and `v1_text` of a `BadValue`. Don't change v1's words.

## Choosing a key

A key is permanent: translations and other programs rely on it. The wording of the
English can change, but the key can't.

1. **First what it is about, then what is wrong with it:** `light_not_active`,
   `device_not_found`, `name_in_use`, `port_out_of_range`. In lower case, with
   `_` between the words, and at least two of them.
2. **In the words that people see.** It is a `light`, not a virtual, a `pad_set`, not a
   venue, and a `picture`, not an asset. No names of classes, files, functions or
   HTTP statuses: these can change.
3. **What happened, not where.** Not the page or the request it came from, so that
   the same sentence can be used elsewhere.
4. **One key for one sentence.** The same sentence in two places has one key. Two
   sentences never share one, even when they're about the same problem.
5. If the sentence says what to do about it, the key still names what is wrong:
   `serial_port_not_opened`, not `plug_in_device`.
6. Don't use the name of a pydantic error, such as `string_too_short`: clients find those
   in the same place as the keys.
7. If the meaning changes, it's a new sentence and needs a new key. If only the wording
   changes, keep the key.

## Thinking of the translator

A translator sees the key, the English and the names of the values, and nothing else.

- **Write whole sentences.** Never glue one from pieces, and never pass a piece of
  English as a value, such as an article, a verb or "device" for `{kind}`: the
  words around it depend on it in other languages. Write a sentence for each case.
  The name of a setting as programs write it, such as `ip_address`, can be a value:
  it is the same in every language.
- **Name a value by what it is:** `{name}`, `{address}`, `{limit}`, `{count}`,
  not `{x}` or `{value1}`.
- **Give a number as a number,** not as text, and without its unit. Clients format
  it in their own way, and choose between "1 pixel" and "2 pixels".
- **Never pass an exception's own text as a value:** it can contain a password or a
  token, and nobody can translate it. Put an address that someone typed through
  `url_for_log`, which leaves out a login.

## What checks it

After you add or change a sentence, generate [the catalogue](translations.md#the-catalogue) again.

In a test, check the key, the status or the state, not the English: the wording can change.

`tests/test_messages.py` checks the keys and the values. It also counts the
sentences that have no key yet, by file, in `tests/plain_sentences_allowlist.txt`.
The counts may only go down: a new sentence without a key fails the test. After you give
some of them a key, generate the list again:

```shell
uv run python -m tests.test_messages > tests/plain_sentences_allowlist.txt
```

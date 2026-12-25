# Log API

New programs should use [API v2](../api_v2.md). API v1 keeps working, but it gets
nothing new.

## POST /api/log

Writes a line to the log of LedFx, at the level INFO: `Frontend log: Hello`.

```bash
curl -X POST http://localhost:8888/api/log -d '{"text": "Hello"}'
```

Only the printable ASCII characters of `text` are kept, without spaces around them, and at
most 200. The answer is `{"status": "success"}`.

An address can write one line per second. More are refused, with a `payload` of the type
`warning` and the reason `"Rate limit exceeded. Try again later."`. If nothing is left of the
text, the reason is `"Text must contain ASCII characters."`.

## GET /api/log

A websocket that sends the log as it is written: first the latest 100 messages, then each new
one. It has only those of the level INFO and higher.

Any number of clients can be connected at the same time. Each gets every message; one that
reads too slowly misses the oldest of those it has not read. What a client sends is ignored.

When LedFx stops or restarts, it closes the connection with the code **1012**. New
connections get HTTP status 503 while it stops, as for [`/api/websocket`](websocket.md).

### Message Format

Each message is a JSON object with the fields of a
[`LogRecord`](https://docs.python.org/3/library/logging.html#logrecord-attributes) of Python.
These are the useful ones:

```json
{
  "asctime": "2026-12-25 21:41:04,720",
  "created": 1798195264.72,
  "levelname": "INFO",
  "levelno": 20,
  "name": "ledfx.virtuals",
  "message": "Hello",
  "exc_text": null
}
```

`created` is in seconds since 1970. `asctime` is in the time zone of LedFx. `exc_text` has the
traceback of an error.

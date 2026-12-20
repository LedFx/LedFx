"""schema_version 3 -> 4: a WLED device's LED count may be empty.

A WLED device's pixel_count is now null until a probe of the device has
found it, so LedFx can tell a count it never read from a stored one. A
count already in the file was found by a probe, or by the add path's
own request to the device, so every existing entry keeps its count:
the step changes nothing. It exists so that a file a newer LedFx wrote,
which may hold a null count, is marked as newer than an older LedFx
can read.
"""


def v3_to_v4(raw: dict[str, object]) -> dict[str, object]:
    return raw

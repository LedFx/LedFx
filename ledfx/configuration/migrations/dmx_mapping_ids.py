"""schema_version 8 -> 9: each mapping of a DMX input gets an id.

v1 named a mapping by its place in the list, which changes with every delete;
API v2 names it by an id that never changes (ledfx.ids). A mapping's id is
computed from its DMX input's id and its place, so the same file always gives
the same ids: after a save that failed, or a backup put back, nothing that
remembers an id has to learn a new one.

The step is idempotent: a mapping that has an id of the new form keeps it.
Entries it can't read are left as they are.
"""

import hashlib

from ledfx.ids import ID_BITS, IdKind, id_from_number, is_id

DMX_INPUT = "dmx_input"

RawEntry = dict[str, object]


def _computed_id(integration_id: str, place: int, attempt: int) -> str:
    seed = f"{integration_id}\0{place}\0{attempt}"
    # config.json can hold half an emoji, which plain UTF-8 refuses.
    digest = hashlib.sha256(seed.encode("utf-8", "surrogatepass")).digest()
    number = int.from_bytes(digest, "big")
    return id_from_number(IdKind.DMX_MAPPING, number >> (256 - ID_BITS))


def with_mapping_ids(integration_id: str, mappings: list[object]) -> list[object]:
    """mappings, each dict with an id of its own. DMXInput gives them ids
    the same way when it loads, for a mapping that was added by hand."""

    def has_id(mapping: object) -> bool:
        if not isinstance(mapping, dict):
            return False
        mapping_id = mapping.get("id")
        return isinstance(mapping_id, str) and is_id(IdKind.DMX_MAPPING, mapping_id)

    taken = {str(m["id"]) for m in mappings if has_id(m) and isinstance(m, dict)}
    seen: set[str] = set()
    out: list[object] = []
    for place, mapping in enumerate(mappings):
        if not isinstance(mapping, dict):
            out.append(mapping)
            continue
        # A second mapping with the id of another gets an id of its own.
        if has_id(mapping) and mapping["id"] not in seen:
            seen.add(str(mapping["id"]))
            out.append(mapping)
            continue
        attempt = 0
        while (mapping_id := _computed_id(integration_id, place, attempt)) in taken:
            attempt += 1
        taken.add(mapping_id)
        out.append({**mapping, "id": mapping_id})
    return out


def data_with_mapping_ids(
    integration_id: str, data: list[object] | dict[str, object]
) -> list[object] | dict[str, object]:
    """A DMX input's data, with an id for each of its mappings."""
    # data is {"mappings": [...], "paused": bool}, or a bare list of mappings
    # from the first version of the integration.
    if isinstance(data, list):
        return with_mapping_ids(integration_id, data)
    mappings = data.get("mappings")
    if isinstance(mappings, list):
        return {**data, "mappings": with_mapping_ids(integration_id, mappings)}
    return data


def _integration(entry: object) -> object:
    if not isinstance(entry, dict) or entry.get("type") != DMX_INPUT:
        return entry
    integration_id = entry.get("id")
    data = entry.get("data")
    if not isinstance(integration_id, str) or not isinstance(data, (list, dict)):
        return entry
    return {**entry, "data": data_with_mapping_ids(integration_id, data)}


def give_dmx_mappings_ids(raw: RawEntry) -> RawEntry:
    integrations = raw.get("integrations")
    if not isinstance(integrations, list):
        return raw
    return {**raw, "integrations": [_integration(e) for e in integrations]}

"""The step that gives every mapping of a DMX input an id."""

from ledfx.configuration.migrations import MIGRATIONS, run_migrations
from ledfx.configuration.migrations.dmx_mapping_ids import give_dmx_mappings_ids
from ledfx.ids import IdKind, is_id

WASH = {"type": "fixture", "virtual_id": "dj bird"}
KEPT = "dmx_0123456789"


def desk(data: object, integration_id: str = "desk") -> dict[str, object]:
    return {"integrations": [{"id": integration_id, "type": "dmx_input", "data": data}]}


def data_of(raw: dict[str, object]) -> object:
    integrations = raw["integrations"]
    assert isinstance(integrations, list)
    return integrations[0]["data"]


def mappings_of(raw: dict[str, object]) -> list[dict[str, object]]:
    data = data_of(raw)
    found = data["mappings"] if isinstance(data, dict) else data
    assert isinstance(found, list)
    return found


def test_each_mapping_gets_an_id_and_keeps_the_rest() -> None:
    raw = desk({"mappings": [WASH, WASH, {**WASH, "id": KEPT}], "paused": True})
    out = give_dmx_mappings_ids(raw)
    mappings = mappings_of(out)
    ids = [m["id"] for m in mappings]
    assert all(isinstance(i, str) and is_id(IdKind.DMX_MAPPING, i) for i in ids)
    assert len(set(ids)) == 3
    assert ids[2] == KEPT
    assert [{k: v for k, v in m.items() if k != "id"} for m in mappings] == [WASH] * 3
    data = data_of(out)
    assert isinstance(data, dict)
    assert data["paused"] is True


def test_a_second_mapping_with_the_same_id_gets_one_of_its_own() -> None:
    raw = desk({"mappings": [{**WASH, "id": KEPT}, {**WASH, "id": KEPT}]})
    ids = [m["id"] for m in mappings_of(give_dmx_mappings_ids(raw))]
    assert ids[0] == KEPT
    assert ids[1] != KEPT
    assert is_id(IdKind.DMX_MAPPING, str(ids[1]))


def test_the_same_file_gives_the_same_ids_and_a_second_run_changes_nothing() -> None:
    raw = desk([WASH, WASH])  # the first version kept a bare list
    once = give_dmx_mappings_ids(raw)
    assert once == give_dmx_mappings_ids(raw)
    assert give_dmx_mappings_ids(once) == once
    assert mappings_of(once) != mappings_of(
        give_dmx_mappings_ids(desk([WASH, WASH], "other"))
    )


def test_half_an_emoji_in_the_id_of_the_input_is_no_obstacle() -> None:
    """config.json can hold one, and LedFx loads it."""
    mappings = mappings_of(give_dmx_mappings_ids(desk([WASH], "desk\ud83d")))
    assert is_id(IdKind.DMX_MAPPING, str(mappings[0]["id"]))


def test_the_ids_are_frozen() -> None:
    """A restored backup must get the ids it got before."""
    mappings = mappings_of(give_dmx_mappings_ids(desk([WASH, WASH])))
    assert [mapping["id"] for mapping in mappings] == [
        "dmx_t9pmg697xc",
        "dmx_0akqah3h2p",
    ]


def test_what_it_cannot_read_stays() -> None:
    odd: list[dict[str, object]] = [
        {"integrations": "x"},
        desk(None),
        desk({"mappings": "x"}),
        desk(["not a mapping", WASH]),
        {"integrations": [{"id": "music", "type": "spotify", "data": [WASH]}]},
    ]
    for raw in odd[:3] + odd[4:]:
        assert give_dmx_mappings_ids(raw) == raw
    assert mappings_of(give_dmx_mappings_ids(odd[3]))[0] == "not a mapping"


def test_a_file_from_before_gets_the_ids() -> None:
    (step,) = [step for step in MIGRATIONS if step.migrate is give_dmx_mappings_ids]
    out = run_migrations({"schema_version": step.to - 1, **desk([WASH])})
    assert "id" in mappings_of(out)[0]


def test_a_file_of_schema_8_gets_the_ids() -> None:
    """Schema 8 gave the palette its ids, and has no mapping ids yet."""
    out = run_migrations({"schema_version": 8, **desk({"mappings": [WASH, WASH]})})
    ids = [mapping["id"] for mapping in mappings_of(out)]
    assert all(is_id(IdKind.DMX_MAPPING, str(mapping_id)) for mapping_id in ids)
    assert len(set(ids)) == 2

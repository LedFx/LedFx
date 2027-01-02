"""Typed ids: NewType bases on the shared aliases, constrained v2 aliases."""

import json
import uuid

import pytest
from pydantic import TypeAdapter, ValidationError
from typing_extensions import TypeForm

from ledfx.api.v2.models.ids import (
    ControlMappingIdParam,
    DeviceIdParam,
    IntegrationIdParam,
    JobIdParam,
    ListenerIdParam,
    MappingIdParam,
    PadSetIdParam,
    PlaylistIdParam,
    SceneIdParam,
    SegmentDeviceIdParam,
    VirtualIdParam,
)
from ledfx.configuration.fields import (
    X_ENUM_SOURCE,
    DeviceIdSetting,
    PlaylistIdSetting,
    SceneId,
    SceneIdSetting,
    VirtualId,
    VirtualIdSetting,
)
from ledfx.ids import IdKind, new_id


@pytest.mark.parametrize(
    ("param", "kind"),
    [
        (VirtualIdParam, IdKind.VIRTUAL),
        (DeviceIdParam, IdKind.DEVICE),
        (PadSetIdParam, IdKind.VENUE),
        (IntegrationIdParam, IdKind.INTEGRATION),
        (SceneIdParam, IdKind.SCENE),
        (PlaylistIdParam, IdKind.PLAYLIST),
        (MappingIdParam, IdKind.DMX_MAPPING),
        (ControlMappingIdParam, IdKind.CONTROL_MAPPING),
        (ListenerIdParam, IdKind.QLC_LISTENER),
    ],
)
def test_v2_takes_the_ids_that_ledfx_makes(param: TypeForm[str], kind: IdKind) -> None:
    adapter = TypeAdapter[str](param)
    made = new_id(kind, taken=())
    assert adapter.validate_json(json.dumps(made), strict=True) == made
    of_a_preset = new_id(IdKind.USER_PRESET, taken=())
    for other in ["", "dj bird", "gap", of_a_preset, f"{made}\n"]:
        with pytest.raises(ValidationError):
            adapter.validate_python(other)


def test_a_segment_may_name_a_device_by_an_old_id() -> None:
    """The VirtualManager says whether it may, for a device that is gone."""
    adapter = TypeAdapter[str](SegmentDeviceIdParam)
    for device_id in ("gap", "old lamp", new_id(IdKind.DEVICE, taken=())):
        assert adapter.validate_python(device_id) == device_id
    assert adapter.json_schema()[X_ENUM_SOURCE] == "devices"


@pytest.mark.parametrize(
    ("param", "source"),
    [
        (VirtualIdParam, "virtuals"),
        (DeviceIdParam, "devices"),
    ],
)
def test_v2_ids_keep_the_enum_source_marker(param: TypeForm[str], source: str) -> None:
    schema = TypeAdapter[str](param).json_schema()
    assert schema[X_ENUM_SOURCE] == source
    assert "pattern" in schema


@pytest.mark.parametrize(
    "alias", [VirtualIdSetting, DeviceIdSetting, SceneIdSetting, PlaylistIdSetting]
)
def test_shared_aliases_stay_unconstrained(alias: TypeForm[str]) -> None:
    adapter = TypeAdapter[str](alias)
    assert adapter.validate_python("") == ""  # stored configs keep "" defaults
    schema = adapter.json_schema()
    assert schema["type"] == "string"
    assert "minLength" not in schema and "maxLength" not in schema


def test_job_id_is_a_uuid_string() -> None:
    adapter = TypeAdapter[str](JobIdParam)
    job_id = str(uuid.uuid4())
    assert adapter.validate_python(job_id) == job_id
    for bad in [
        "not-a-job",
        "-" * 36,
        "0" * 36,
        "AAAAAAAA-AAAA-4AAA-AAAA-AAAAAAAAAAAA",
    ]:
        with pytest.raises(ValidationError):
            adapter.validate_python(bad)


def _virtual_only(virtual_id: VirtualId) -> str:
    return virtual_id


def test_newtype_ids_are_plain_strings_at_runtime() -> None:
    virtual_id = VirtualId("a")
    assert virtual_id == "a"
    assert type(virtual_id) is str
    # Type-checked by pyrefly: a VirtualId is accepted where one is required.
    assert _virtual_only(virtual_id) == "a"


def test_newtype_ids_are_distinct_to_the_type_checker() -> None:
    # pyrefly fails on an unused ignore, so this ignore proves that a scene id
    # is rejected where a virtual id is required.
    assert _virtual_only(SceneId("a")) == "a"  # pyrefly: ignore[bad-argument-type]

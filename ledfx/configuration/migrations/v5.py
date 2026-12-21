"""schema_version 4 -> 5: a device part's virtual names its device.

A WLED segment, a LIFX Mirror ring or a Launchpad pad group gets a virtual
of its own when the device is added. Those virtuals now record which
device and which part they were made for (VirtualEntry.part_of), so
LedFx finds a part by that link instead of by the virtual's name.

Before, the only trace was the name, "<device name>-<part name>", the
auto_generated flag and the segments. This step links a virtual that has
all three: auto_generated, not a device's own virtual, segments on exactly
one device, and a name starting with that device's name and "-". The part
key comes from the rest of the name where it says which part it is:
- a LIFX ring "Front" or "Back" is "front" or "back";
- a Launchpad pad group is its name in lower case.
Anything else is linked with part None. That includes every WLED segment:
the entry keeps no segment id, and the name may be the user's ("Seg-2"
can name slot 5), so a key taken from it could name the wrong slot.

Entries this step can't read (a device id that isn't a string, say) are
left as they are, for validation to quarantine.

The step is idempotent: an entry that has a part_of is left alone.
"""

_LIFX_RINGS = {"Front": "front", "Back": "back"}


def part_key(device_type: object, part_name: str) -> str | None:
    """The key a device of this type gives the part named part_name, or
    None when the name doesn't say."""
    if device_type == "lifx":
        return _LIFX_RINGS.get(part_name)
    if device_type == "launchpad":
        return part_name.lower()
    return None


class _StoredDevice:
    """What the step reads of a stored device entry."""

    def __init__(self, device_type: object, name: str) -> None:
        self.device_type = device_type
        self.name = name


def stored_devices(raw: dict[str, object]) -> dict[str, _StoredDevice]:
    """The well-formed device entries, by id."""
    devices = raw.get("devices")
    found: dict[str, _StoredDevice] = {}
    if not isinstance(devices, list):
        return found
    for entry in devices:
        if not isinstance(entry, dict):
            continue
        config = entry.get("config")
        if not isinstance(config, dict):
            continue
        device_id = entry.get("id")
        name = config.get("name")
        if isinstance(device_id, str) and isinstance(name, str):
            found[device_id] = _StoredDevice(entry.get("type"), name)
    return found


def only_device_id(segments: object) -> str | None:
    """The device every segment is on, or None when the segments are
    missing, malformed or on more than one device."""
    if not isinstance(segments, list) or segments == []:
        return None
    device_ids: set[str] = set()
    for segment in segments:
        if not isinstance(segment, list) or len(segment) != 4:
            return None
        device_id = segment[0]
        if not isinstance(device_id, str):
            return None
        device_ids.add(device_id)
    if len(device_ids) != 1:
        return None
    return device_ids.pop()


def migrate_virtual(entry: object, devices: dict[str, _StoredDevice]) -> object:
    """entry with part_of set when it was made as a device's part."""
    if not isinstance(entry, dict) or "part_of" in entry:
        return entry
    if entry.get("auto_generated") is not True or entry.get("is_device"):
        return entry
    device_id = only_device_id(entry.get("segments"))
    if device_id is None:
        return entry
    device = devices.get(device_id)
    if device is None:
        return entry
    config = entry.get("config")
    name = config.get("name") if isinstance(config, dict) else None
    prefix = f"{device.name}-"
    if not isinstance(name, str) or not name.startswith(prefix):
        return entry
    part = part_key(device.device_type, name[len(prefix) :])
    return {**entry, "part_of": {"device_id": device_id, "part": part}}


def v4_to_v5(raw: dict[str, object]) -> dict[str, object]:
    virtuals = raw.get("virtuals")
    if not isinstance(virtuals, list):
        return raw
    devices = stored_devices(raw)
    return {**raw, "virtuals": [migrate_virtual(entry, devices) for entry in virtuals]}

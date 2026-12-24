"""schema_version 13 -> 14: stored Open Pixel Control devices stay on UDP.

LedFx sent Open Pixel Control over UDP only. How it sends became a setting, sync_mode,
whose default for new devices is "TCP", as most servers take nothing else. A device
stored without the setting has a server that takes UDP, or never worked: the step
writes "UDP" into it, so that nothing changes for it.

The step is idempotent: a device that has the setting is left alone.
"""


def _device(entry: object) -> object:
    if not isinstance(entry, dict) or entry.get("type") != "open_pixel_control":
        return entry
    config = entry.get("config")
    if not isinstance(config, dict) or "sync_mode" in config:
        return entry
    return {**entry, "config": {**config, "sync_mode": "UDP"}}


def keep_opc_on_udp(raw: dict[str, object]) -> dict[str, object]:
    devices = raw.get("devices")
    if not isinstance(devices, list):
        return raw
    return {**raw, "devices": [_device(entry) for entry in devices]}

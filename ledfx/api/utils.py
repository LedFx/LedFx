"""Config keys the /api/config endpoints accept per section."""

from ledfx.configuration.models import AudioInputConfig, validate_dict
from ledfx.configuration.paths import _default_wled_settings

PERMITTED_KEYS = {
    "audio": (
        "min_volume",
        "audio_device",
        "delay_ms",
        "pitch_method",
        "onset_method",
        "pitch_tolerance",
    ),
    "silence_scene": ("enabled", "scene_id", "timeout_seconds"),
    "melbanks": (
        "max_frequencies",
        "min_frequency",
        "peak_isolation",
        "coeffs_type",
        "samples",
    ),
    "melbank_collection": (
        "name",
        "min_frequency",
        "max_frequency",
    ),
    "wled_preferences": tuple(_default_wled_settings.keys()),
    "core": (
        "host",
        "port",
        "port_s",
        "dev_mode",
        "scan_on_startup",
        "create_segments",
        "visualisation_fps",
        "visualisation_maxlen",
        "transmission_mode",
        "global_transitions",
        "global_brightness",
        "melbank_collection",
        "flush_on_deactivate",
        "ui_brightness_boost",
        "startup_scene_id",
        "startup_playlist_id",
        "lifx_broadcast_address",
        "lifx_discovery_timeout",
        "sendspin_always_on",
        "allowed_origins",
        "allowed_hosts",
        "allow_null_origin",
    ),
}


def resolve_audio_config(model: type[AudioInputConfig], data: dict[str, object]):
    """Resolve the selected audio input for a GET response."""
    from ledfx.effects.audio import SENDSPIN_ONLY, AudioInputSource

    config = validate_dict(model, data, runtime=not SENDSPIN_ONLY)
    if SENDSPIN_ONLY:
        # A saved index may belong to another server, or may predate any
        # Sendspin selection. Resolve only by the saved server name.
        name = config["audio_device_name"]
        index = (
            AudioInputSource.get_device_index_by_name(name)
            if name.startswith("SENDSPIN: ")
            else -1
        )
        config["audio_device"] = index if index != -1 else None
    return config

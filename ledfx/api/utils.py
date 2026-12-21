"""Helpers the API endpoints share."""

from ledfx.configuration.models import AudioInputConfig, validate_dict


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

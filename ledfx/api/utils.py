"""Helpers the API endpoints share."""

from ledfx.configuration.models import AudioInputConfig, validate_dict


def resolve_audio_config(model: type[AudioInputConfig], data: dict[str, object]):
    """Resolve the selected audio input for a GET response."""
    from ledfx.effects.audio import SENDSPIN_ONLY, AudioInputSource

    stored = model.model_validate(data)
    index = AudioInputSource.index_now(stored)
    if SENDSPIN_ONLY and not stored.audio_device_name.startswith("SENDSPIN: "):
        # The index may predate any Sendspin selection.
        index = None
    return validate_dict(
        model, {**data, "audio_device": index}, runtime=not SENDSPIN_ONLY
    )

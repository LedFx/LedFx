"""schema_version 20 -> 21: LedFx finds beats with beatnn.

LedFx 2 wrote "tempo_method": "default" into every config, and had no beatnn. So there
it is nobody's choice, and the step changes it. The settings offered beatnn when configs
had version `OFFERED_SINCE`. In a file of that version or a newer one, such as those of
3.0.0rc1, "default" may be the choice of somebody who tried both. LedFx wrote it by
itself there too, and nothing tells the two apart, so it stays. So does any other method.
"""

OFFERED_SINCE = 5


def find_beats_with_beatnn(raw: dict[str, object]) -> dict[str, object]:
    """For a config from before beatnn was offered."""
    audio = raw.get("audio", {})
    if not isinstance(audio, dict) or audio.get("tempo_method", "default") != "default":
        return raw
    return {**raw, "audio": {**audio, "tempo_method": "beatnn"}}

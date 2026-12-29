"""schema_version 20 -> 21: LedFx finds beats with beatnn.

LedFx 2 wrote "tempo_method": "default" into every config, and had no beatnn. 3.0.0rc1 had
it, but wrote "default" by itself too, so nothing tells whether somebody chose that. The
step switches everybody once, also who tried both and went back. Whoever chooses "default"
after the update keeps it, as this step doesn't run on a file that has version 21. Any
other method stays.
"""


def find_beats_with_beatnn(raw: dict[str, object]) -> dict[str, object]:
    audio = raw.get("audio", {})
    if not isinstance(audio, dict) or audio.get("tempo_method", "default") != "default":
        return raw
    return {**raw, "audio": {**audio, "tempo_method": "beatnn"}}

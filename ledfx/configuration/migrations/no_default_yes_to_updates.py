"""schema_version 17 -> 18: whether LedFx looks for updates by itself is asked.

Before 3.0.0 was out, its development builds had check_for_updates on without asking,
and wrote that into config.json. So a true in an older file is nobody's answer. The
step takes it out, and LedFx asks. A false was somebody's choice, and stays. LedFx 2
didn't have the setting.
"""

SETTING = "check_for_updates"


def forget_the_default_yes_to_updates(raw: dict[str, object]) -> dict[str, object]:
    if raw.get(SETTING) is not True:
        return raw
    return {name: value for name, value in raw.items() if name != SETTING}

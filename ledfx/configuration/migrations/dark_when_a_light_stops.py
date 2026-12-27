"""schema_version 16 -> 17: "Dark when a light stops" is on for everybody.

Until LedFx 3.0.0, the LEDs of a light that stopped kept their last picture unless
flush_on_deactivate was on, and few people knew of it. A new config has it on. The step
switches it on once in an older one, also where it was off: whoever wants it off
switches it off again, and that stays, as this step doesn't run on a file that has
version 17. The report says so, as it matters to who shares the lights with another
program: with it on, LedFx sends black while "Send to the lights" is off.
"""

from ledfx.configuration.migrations.report import Cause, MigrationReport

SETTING = "flush_on_deactivate"

_SWITCHED_ON = Cause(
    "dark_when_a_light_stops",
    '"Dark when a light stops" is on now, so a light that stops goes black. With "Send to'
    ' the lights" off, LedFx goes on sending black. If another program is to have the'
    ' lights then, switch "Dark when a light stops" off in the settings, under Advanced',
)


def go_dark_when_a_light_stops(
    raw: dict[str, object], report: MigrationReport
) -> dict[str, object]:
    if raw.get(SETTING) is True:
        return raw
    report.add_removed(SETTING, _SWITCHED_ON, None)
    return {**raw, SETTING: True}

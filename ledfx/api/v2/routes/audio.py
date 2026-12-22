"""v2: the audio inputs."""

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.audio import AudioDevices

router = Router(tag="audio")


@router.get("/audio/devices")
async def list_audio_devices(ledfx: LedFxDep) -> AudioDevices:
    """List the audio inputs, and tell what LedFx hears.

    An input keeps its id when it is unplugged and comes back. Equal inputs are
    told apart by their order in the list, so when one of them goes, another
    can take its id. The chosen input stays in the list while it is unplugged,
    with available false.

    chosen_id is null until an input is chosen or first opened: with none
    chosen, LedFx opens the system's default and keeps it as the choice.
    active_id is the input that is open now. It is another one than the chosen
    one while LedFx uses a substitute.

    state is running (within the last second it was louder than the audio
    setting min_volume), silent, failed (no input could be opened, or LedFx
    can't read what the open one sends) or idle: nothing needs audio, so the
    input is closed. reason says in a sentence what is wrong with the chosen
    input, and is null when all is well.
    """
    return AudioDevices.of(ledfx.audio_service.input_status())

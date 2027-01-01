"""v2: the audio inputs."""

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.jobs import JobsDep
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.audio import AudioDevices
from ledfx.api.v2.models.jobs import Job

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

    beat_reason says why LedFx finds the beat in another way than chosen, and is null
    when it does as chosen.
    """
    return AudioDevices.of(ledfx.audio_service.input_status())


@router.post("/audio/devices/refresh", status=202)
async def refresh_audio_devices(ledfx: LedFxDep, jobs: JobsDep) -> Job:
    """Look for the sound inputs of LedFx's machine again.

    LedFx does this by itself when the system says that an input came or went. Ask
    for it when one is missing, as after a sound server that started later than
    LedFx. Answers at once with a job, which usually ends within a few seconds and
    can't be cancelled; read it with GET /jobs/{job_id}. Its result is null: read
    GET /audio/devices once it has ended. It succeeds also when nothing has changed.
    It fails when LedFx can't read the list, and after 30 seconds when the sound
    system hangs.

    An open input is closed for this and opened again, so LedFx hears nothing for
    that moment, also from a Sendspin or Snapcast server. The chosen input stays
    chosen, also when the system has given it another number, and when it is gone.
    While LedFx looks, another request gets the same job.
    """
    return jobs.running("refresh-audio-devices") or jobs.start(
        "refresh-audio-devices", ledfx.audio_service.look_for_inputs()
    )

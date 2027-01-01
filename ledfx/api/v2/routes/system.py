"""LedFx as a program: its state, updates, shutdown and restart, and the small
routes about its clients and its computer. Clients detect v2 by GET /system
answering 200."""

import asyncio
from platform import platform
from typing import TYPE_CHECKING, Annotated

from aiohttp import web

from ledfx.api.v2.core.binding import Depends, LedFxDep
from ledfx.api.v2.core.jobs import Jobs, JobsDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.install_job import current_install, start_install
from ledfx.api.v2.models.jobs import Job
from ledfx.api.v2.models.system import (
    ConnectedClient,
    CrashReport,
    LedFxUpdate,
    LogLine,
    Notification,
    ProblemRecording,
    SerialPort,
    StopRequest,
    SupportPackage,
    SystemInfo,
    SystemUpdate,
)
from ledfx.api.v2.problem_recording import ProblemRecorderDep
from ledfx.api.v2.support_package import support_package
from ledfx.client_log import RateLimited
from ledfx.crash_reports import example_report
from ledfx.devices import serial_ports
from ledfx.errors import Conflict, Invalid, NotReady
from ledfx.installation import installation_kind
from ledfx.notifications import notify
from ledfx.power import RESTART_EXIT_CODE, SHUTDOWN_EXIT_CODE, stop_later
from ledfx.updates import why_not_to_install

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

router = Router(tag="system")

_AT_ONCE = StopRequest()


def _client_address(request: web.Request) -> str:
    return request.remote or "unknown"


ClientAddress = Annotated[str, Depends(_client_address)]


async def _system_info(ledfx: "LedFxCore") -> SystemInfo:
    # In a thread: Windows can take long to say which version it is.
    return SystemInfo.of(ledfx, platform=await asyncio.to_thread(platform))


async def _known_update(ledfx: "LedFxCore", jobs: Jobs) -> LedFxUpdate:
    # In a thread: it reads files.
    installation = await asyncio.to_thread(installation_kind)
    why_no_update = await asyncio.to_thread(
        why_not_to_install,
        installation,
        offline=ledfx.offline_mode,
        config_dir=ledfx.config_dir,
    )
    installing = current_install(jobs)
    return LedFxUpdate.of(
        ledfx.updates.known(),
        installation,
        why_no_update=why_no_update,
        install_job_id=None if installing is None else installing.id,
        last_install=ledfx.updates.last_install,
    )


@router.get("/system")
async def get_system(ledfx: LedFxDep) -> SystemInfo:
    """Get what LedFx is and how it runs."""
    return await _system_info(ledfx)


@router.patch("/system")
async def update_system(body: Partial[SystemUpdate], ledfx: LedFxDep) -> SystemInfo:
    """Turn the lights off or on again, or pause the sending to them.

    Turn them off to have it dark: nothing but lights_off: false lights them
    again, whatever starts meanwhile, apart from a test pattern. They then show
    what their effects are at. While the sending is paused too, that is the last
    picture before the pause.

    LedFx saves neither: after a restart the lights are on, and it sends to them.
    Both also work in safe mode.
    """
    update = body.apply(
        SystemUpdate(
            lights_off=ledfx.devices.lights_off, sending_paused=ledfx.virtuals.paused
        )
    )
    if ("lights_off",) in body.changed:
        ledfx.devices.set_lights_off(update.lights_off)
    if ("sending_paused",) in body.changed:
        ledfx.virtuals.set_paused(update.sending_paused)
    return await _system_info(ledfx)


@router.get("/system/update")
async def get_update(ledfx: LedFxDep, jobs: JobsDep) -> LedFxUpdate:
    """Get what LedFx knows of a newer one.

    LedFx asks nobody for this answer. It looks by itself when it starts and then
    about once a day, but only if the user said yes to that: the setting
    check_for_updates is null until somebody chooses, and null is a no. It never
    looks when it runs with --offline or is not a release itself.
    """
    return await _known_update(ledfx, jobs)


@router.post("/system/update/check")
async def check_for_update(ledfx: LedFxDep, jobs: JobsDep) -> LedFxUpdate:
    """Look for a newer LedFx now, because the user wants to know.

    LedFx asks GitHub, whatever the setting check_for_updates says, unless it got an
    answer within the last minute. So a client must not send this by itself, without
    the user. LedFx asks nobody when it runs with --offline or is not a release
    itself.
    """
    await ledfx.updates.look_for_client(asked_by_user=True)
    return await _known_update(ledfx, jobs)


@router.post("/system/update/install", status=202, errors=[Conflict, NotReady])
async def install_update(ledfx: LedFxDep, jobs: JobsDep) -> Job:
    """Update LedFx to its newest release. Only when a person asks for it.

    Answers with a job; read it with GET /jobs/{job_id}. LedFx downloads the update,
    checks that it is ours, and hands it over. Its progress has what LedFx is doing,
    and how much of the download is there. The job can be cancelled until the
    download is done. One that failed says why in problem, and LedFx goes on as before.

    Once the job has succeeded, LedFx ends, so the lights go dark for some seconds. The
    new LedFx starts with the same options, and doesn't know the job: last_install of
    GET /system/update says what came of it. Somebody who shuts LedFx down before that
    gets no update. While a job runs, another request gets the same one.

    Answers 409 while can_install of GET /system/update is false, with the reason that
    it gives. LedFx asks GitHub anew before it starts, so it is a 409 too for a release
    that was called back, and a 503 when GitHub doesn't answer.
    """
    return await start_install(ledfx, jobs)


@router.get("/system/crash-report-example")
async def get_crash_report_example() -> CrashReport:
    """Get an example of a crash report.

    A client can show it when it asks whether LedFx may send crash reports (the
    setting crash_reports). It is made as a real report is, for an error that
    did not happen, and LedFx does not send it.
    """
    return CrashReport.model_validate(await asyncio.to_thread(example_report))


@router.get("/system/support-package", keep=False)
async def get_support_package(
    ledfx: LedFxDep,
    jobs: JobsDep,
    recorder: ProblemRecorderDep,
    record: bool = True,
) -> SupportPackage:
    """Make the file that people add to a report about a problem.

    It has the log, the settings, the state of the lights and the version. Passwords
    and keys are left out. Names, ids and addresses are replaced, the same one by the
    same word everywhere, such as [Light 1]. No program finds everything: show the
    texts in files before somebody posts the zip, and say that everybody can read what
    is posted.

    LedFx sends it nowhere and keeps no copy, and the zip holds exactly the texts in
    files.

    What somebody recorded (POST /system/problem-recording/start) is in it, also while that
    still runs. Without one, LedFx first records for about 10 seconds what it does;
    with record=false it doesn't, and answers at once. While one is being made, another
    request gets the same one. It also works in safe mode.
    """
    package = await support_package(ledfx, jobs, recorder, record=record)
    # In a thread: it can be some megabytes.
    return await asyncio.to_thread(SupportPackage.of, package)


@router.get("/system/problem-recording")
async def get_problem_recording(recorder: ProblemRecorderDep) -> ProblemRecording:
    """Get whether LedFx records what it does, for a support package.

    There is one at most, which all clients share. It is gone once LedFx has been
    restarted.
    """
    return recorder.shown()


@router.post("/system/problem-recording/start")
async def start_problem_recording(recorder: ProblemRecorderDep) -> ProblemRecording:
    """Start recording what LedFx does, so that somebody can make a problem happen.

    LedFx records how fast each light is drawn, how busy the computer is, and the log
    with more details. One that runs already goes on; one that was stopped makes way.
    It ends by itself after longest_s.
    """
    recorder.start()
    return recorder.shown()


@router.post("/system/problem-recording/stop", errors=[Conflict])
async def stop_problem_recording(recorder: ProblemRecorderDep) -> ProblemRecording:
    """Stop recording, and keep it for the next support package.

    LedFx keeps it for an hour, or until it is deleted or the next one starts. Answers
    409 if there is none, as after a restart.
    """
    recorder.stop()
    return recorder.shown()


@router.delete("/system/problem-recording", status=204)
async def delete_problem_recording(recorder: ProblemRecorderDep) -> None:
    """Throw the recording away, also while it runs."""
    recorder.remove()


@router.post("/system/shutdown", status=202)
async def shut_down(ledfx: LedFxDep, body: StopRequest = _AT_ONCE) -> None:
    """Shut LedFx down, at once or after delay_s."""
    stop_later(ledfx, SHUTDOWN_EXIT_CODE, body.delay_s)


@router.post("/system/restart", status=202)
async def restart(ledfx: LedFxDep, body: StopRequest = _AT_ONCE) -> None:
    """Restart LedFx, at once or after delay_s."""
    stop_later(ledfx, RESTART_EXIT_CODE, body.delay_s)


@router.post("/notifications", status=204)
async def create_notification(body: Notification, ledfx: LedFxDep) -> None:
    """Show a notification on LedFx's computer.

    It shows in the tray, where LedFx has an icon there, and in the log.
    """
    notify(ledfx, body.title, body.text)


@router.post("/logs", status=204, errors=[RateLimited])
async def write_log(body: LogLine, ledfx: LedFxDep, address: ClientAddress) -> None:
    """Write a line to LedFx's log.

    LedFx keeps the printable ASCII characters of the text, and refuses a text
    without any. Each address can write one line a second.
    """
    try:
        ledfx.client_log.write(body.text, address)
    except Invalid as error:
        raise Invalid(error.told, loc=("body", "text")) from error


@router.get("/clients")
async def list_clients() -> list[ConnectedClient]:
    """List the clients that said who they are over the websocket, of v2 or of v1."""
    return ConnectedClient.all()


@router.get("/serial-ports")
async def list_serial_ports() -> list[SerialPort]:
    """List the serial ports that LedFx's computer has now."""
    return [SerialPort(id=port) for port in await asyncio.to_thread(serial_ports)]

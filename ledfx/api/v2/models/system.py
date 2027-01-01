"""System models: LedFx as a program, its clients and its computer."""

import base64
import datetime
import os
from datetime import UTC
from platform import python_version
from typing import TYPE_CHECKING, Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from ledfx.api.v2.core.message import WHICH_SENTENCE, MessageKey, message_key
from ledfx.api.websocket import ClientType, WebsocketConnection
from ledfx.client_log import MAX_LINE_LENGTH
from ledfx.configuration.fields import JobId
from ledfx.consts import PROJECT_VERSION
from ledfx.flac import FLAC_AVAILABLE
from ledfx.installation import InstallationKind
from ledfx.messages import Told
from ledfx.nowplaying.local_players import can_read_local_players
from ledfx.power import MAX_STOP_DELAY_S
from ledfx.self_update import LastInstall as KnownLastInstall
from ledfx.sendspin import SENDSPIN_AVAILABLE
from ledfx.silence_scene import SilenceSceneState
from ledfx.support_package import SupportPackage as MadeSupportPackage
from ledfx.updates import KnownUpdate, UpdateStatus, is_release
from ledfx.utils import currently_frozen, runs_in_container

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_CLOSED = ConfigDict(extra="forbid", frozen=True)

# The tray shows "title:\ntext", and Windows takes 255 characters at most.
MAX_NOTIFICATION_TITLE = 64
MAX_NOTIFICATION_TEXT = 180


class Features(BaseModel):
    """What this LedFx can do beyond what every LedFx can."""

    model_config = _CLOSED

    sendspin: bool
    snapcast_flac: Annotated[
        bool,
        Field(
            description="Whether it can decode a Snapcast stream in flac, "
            "snapserver's default codec. If not, the stream must be in pcm."
        ),
    ]
    local_players: Annotated[
        bool,
        Field(
            description="Whether it can ask the media players on its computer what "
            "they play (Windows and Linux). If not, as on a Mac, local_players of "
            "/now-playing only says whether LedFx searches for the covers of songs "
            "that Soloist plays."
        ),
    ]


class SilenceSceneStatus(BaseModel):
    """What the silence scene is doing. Its settings are in GET /config."""

    model_config = _CLOSED

    state: SilenceSceneState
    audio_silent: Annotated[
        bool | None, Field(description="null until LedFx has listened to the audio")
    ]
    reason: Annotated[
        str | None, Field(description="What last changed audio_silent, such as audio")
    ]
    recovery_pending: Annotated[
        bool,
        Field(description="Whether LedFx has yet to bring back what played before"),
    ]
    lights_let_go: Annotated[
        bool,
        Field(
            description="Whether LedFx has stopped sending to the lights until the "
            "sound is back (the action let_go in the settings). What runs on them goes on, and "
            "so do the previews"
        ),
    ]


LightsOff = Annotated[
    bool,
    Field(
        description="Whether the lights are off. LedFx sends them black, and what "
        "runs on them goes on, as the previews show. These are the lights that LedFx "
        "lights, or comes to light meanwhile. One that it doesn't use stays as it is, "
        "or goes black if it may still show the last picture that LedFx sent"
    ),
]
SendingPaused = Annotated[
    bool,
    Field(
        description="Whether LedFx has stopped sending to the lights. What they show "
        "then is up to them: a WLED goes back to its own effect after a moment, and "
        "others keep the last picture. With the setting flush_on_deactivate, LedFx "
        "turns them black and keeps them so"
    ),
]


class SystemInfo(BaseModel):
    """LedFx itself: what it is, and how it runs."""

    model_config = _CLOSED

    id: Annotated[
        str | None,
        Field(
            description="Which LedFx this is, to know it again at another address. It "
            "stays the same after a restart, an update and POST /config/reset; POST "
            "/config/import takes the one in the file, if there is one. It is no "
            "proof: whoever reaches LedFx can read it. null in safe mode"
        ),
    ]
    name: str
    version: str
    api_versions: list[Literal["v1", "v2"]]
    github_sha: Annotated[
        str | None, Field(description="The commit of this build, or null if unknown")
    ]
    is_release: bool
    offline: Annotated[
        bool,
        Field(
            description="Whether LedFx runs with --offline: it sends no crash reports "
            "and doesn't check for updates, whatever the settings say"
        ),
    ]
    dev_mode: bool
    python_version: str
    platform: Annotated[
        str,
        Field(
            description="The operating system, its version and the processor's kind, "
            "such as Windows-11-10.0.26100-SP0"
        ),
    ]
    frozen: Annotated[
        bool, Field(description="Whether this is the app, with a Python of its own")
    ]
    container: Annotated[
        bool,
        Field(description="Whether LedFx runs in Docker, Podman or Kubernetes"),
    ]
    url: Annotated[str, Field(description="Where a browser finds LedFx")]
    hosts: Annotated[
        list[str], Field(description="The IP addresses of LedFx's computer")
    ]
    config_error: Annotated[
        str | None,
        Field(
            description="Why LedFx saves no changes, or null when it does. It is in "
            "safe mode, or could not write config.json: it then still takes changes, "
            "and tries again until they are saved"
        ),
    ]
    config_error_message: Annotated[
        MessageKey | None, Field(description=WHICH_SENTENCE.format("config_error"))
    ]
    restart_required: Annotated[
        bool, Field(description="Whether a changed setting waits for a restart")
    ]
    lights_off: LightsOff
    sending_paused: SendingPaused
    features: Features
    silence_scene: Annotated[
        SilenceSceneStatus | None, Field(description="null while LedFx starts")
    ]

    @classmethod
    def of(cls, ledfx: "LedFxCore", platform: str) -> Self:
        silence_scene = ledfx.silence_scene
        settings = ledfx.settings
        in_safe_mode = settings.safe_mode_reason is not None
        config_error = settings.why_nothing_is_saved
        return cls(
            # Without its config LedFx makes one up, for this run only.
            id=None if in_safe_mode else settings.stored.instance_id,
            name="LedFx Controller",
            version=PROJECT_VERSION,
            api_versions=["v1", "v2"],
            github_sha=os.getenv("GITHUB_SHA"),
            is_release=is_release(),
            offline=ledfx.offline_mode,
            dev_mode=ledfx.settings.stored.dev_mode,
            python_version=python_version(),
            platform=platform,
            frozen=currently_frozen(),
            container=runs_in_container(),
            url=ledfx.http.base_url,
            hosts=ledfx.hosts,
            config_error=None if config_error is None else str(config_error),
            config_error_message=message_key(config_error),
            restart_required=ledfx.settings.restart_required,
            lights_off=ledfx.devices.lights_off,
            sending_paused=ledfx.virtuals.paused,
            features=Features(
                sendspin=SENDSPIN_AVAILABLE,
                snapcast_flac=FLAC_AVAILABLE,
                local_players=can_read_local_players(),
            ),
            silence_scene=None
            if silence_scene is None
            else SilenceSceneStatus.model_validate(
                silence_scene.shown, from_attributes=True
            ),
        )


class SystemUpdate(BaseModel):
    """What a client can change about the running LedFx. Nothing of it is saved."""

    model_config = _CLOSED

    lights_off: LightsOff
    sending_paused: SendingPaused


class Release(BaseModel):
    model_config = _CLOSED

    version: str
    age_days: int
    url: Annotated[str, Field(description="Its page, with the downloads")]
    notes: Annotated[
        str,
        Field(
            description="What is new in it, as plain text: the first lines, up to "
            "4,000 characters. All of it is at url. Can be empty"
        ),
    ]


class LastInstall(BaseModel):
    """What came of the last update that LedFx installed itself."""

    model_config = _CLOSED

    from_version: str
    to_version: str
    started_at: Annotated[
        AwareDatetime,
        Field(description="When. It tells one install from the next"),
    ]
    succeeded: Annotated[
        bool,
        Field(
            description="Whether the new LedFx runs now. If not, the one before it goes "
            "on"
        ),
    ]
    failure_reason: Annotated[
        str | None,
        Field(description="Why it did not succeed, for people, or null when it did"),
    ]
    failure_reason_message: Annotated[
        MessageKey | None, Field(description=WHICH_SENTENCE.format("failure_reason"))
    ]

    @classmethod
    def of(cls, last: KnownLastInstall) -> Self:
        return cls(
            from_version=last.install.from_version,
            to_version=last.install.to_version,
            started_at=last.install.started_at,
            succeeded=last.failure is None,
            failure_reason=None if last.failure is None else str(last.failure),
            failure_reason_message=message_key(last.failure),
        )


class LedFxUpdate(BaseModel):
    """Whether there is a newer LedFx, and how this one gets it."""

    model_config = _CLOSED

    status: Annotated[
        UpdateStatus,
        Field(
            description="available: latest is newer than this LedFx. up_to_date: it "
            "isn't. not_checked: LedFx has no answer yet. check_failed: it got none, "
            "and has none from before. Without a look latest is null: offline (LedFx "
            "runs with --offline) and not_a_release (this LedFx is none), where it "
            "never looks, and turned_off (nobody said yes in the setting "
            "check_for_updates, or LedFx is an app of Home Assistant, and nobody has "
            "looked themselves)"
        ),
    ]
    current_version: str
    latest: Annotated[
        Release | None,
        Field(
            description="The latest release that LedFx heard of. It can be older than "
            "this LedFx. It stays when a later look fails"
        ),
    ]
    checked_at: Annotated[
        AwareDatetime | None, Field(description="When LedFx heard of latest")
    ]
    last_check_failed: Annotated[
        bool,
        Field(description="Whether the last look got no answer"),
    ]
    installation: Annotated[
        InstallationKind,
        Field(
            description="How this LedFx was installed. windows_setup, windows_zip and "
            "mac_app are our downloads. docker is our image, and home_assistant an app "
            "of Home Assistant. uv_tool: with `uv tool install`. python_package: in "
            "another way, such as with pip. source: it runs from its code, or somebody "
            "built it"
        ),
    ]
    can_install: Annotated[
        bool,
        Field(
            description="Whether this LedFx can install latest itself now, with "
            "POST /system/update/install. It can some seconds after it has heard of a "
            "newer one, once it has checked that one. If not, "
            "cannot_install_reason says why, and installation how people get it"
        ),
    ]
    cannot_install_reason: Annotated[
        str | None,
        Field(description="Why it can't, for people, or null when it can"),
    ]
    cannot_install_reason_message: Annotated[
        MessageKey | None,
        Field(description=WHICH_SENTENCE.format("cannot_install_reason")),
    ]
    install_job_id: Annotated[
        JobId | None,
        Field(description="The job that installs an update now, or null"),
    ]
    last_install: Annotated[
        LastInstall | None,
        Field(
            description="What came of the last update that LedFx installed itself. Null "
            "when there was none, or when somebody has installed another version since"
        ),
    ]

    @classmethod
    def of(
        cls,
        known: KnownUpdate,
        installation: InstallationKind,
        *,
        why_no_update: Told | None,
        install_job_id: JobId | None,
        last_install: KnownLastInstall | None,
    ) -> Self:
        """why_no_update: why this LedFx can't install any update itself."""
        latest = known.latest
        why_not = why_no_update or known.no_package
        return cls(
            status=known.status,
            current_version=PROJECT_VERSION,
            latest=None
            if latest is None
            else Release(
                version=latest.version,
                age_days=latest.age_days,
                url=latest.url,
                notes=latest.notes,
            ),
            checked_at=known.checked_at,
            last_check_failed=known.last_check_failed,
            installation=installation,
            can_install=why_not is None,
            cannot_install_reason=None if why_not is None else str(why_not),
            cannot_install_reason_message=message_key(why_not),
            install_job_id=install_job_id,
            last_install=None if last_install is None else LastInstall.of(last_install),
        )


class CrashReport(BaseModel):
    """A crash report, in Sentry's format."""

    model_config = ConfigDict(extra="allow", frozen=True)


class ProblemRecording(BaseModel):
    """What LedFx records while somebody makes a problem happen."""

    model_config = _CLOSED

    state: Annotated[
        Literal["none", "running", "stopped"],
        Field(description="stopped: it is in the next support package"),
    ]
    started_at: AwareDatetime | None
    duration_s: Annotated[float, Field(description="How long it is until now")]
    longest_s: Annotated[float, Field(description="It ends by itself after that")]
    ended_by_itself: bool


class SupportPackageFile(BaseModel):
    """One of the files in a support package."""

    model_config = _CLOSED

    name: Annotated[str, Field(description="Such as ledfx.log")]
    text: Annotated[str, Field(description="All that is in it")]


class SupportPackage(BaseModel):
    """What others need to help with a problem, as one file to save."""

    model_config = _CLOSED

    file_name: Annotated[
        str,
        Field(description="What to save it as, such as ledfx-support-2026-12-29.zip"),
    ]
    files: Annotated[
        list[SupportPackageFile],
        Field(
            description="What is in the zip, in the order to show it. A later LedFx can "
            "add a file"
        ),
    ]
    zip_base64: Annotated[
        str, Field(description="The zip with exactly these files, in base64")
    ]

    @classmethod
    def of(cls, package: MadeSupportPackage) -> Self:
        return cls(
            file_name=package.file_name,
            files=[
                SupportPackageFile(name=file.name, text=file.text)
                for file in package.files
            ],
            zip_base64=base64.b64encode(package.zipped).decode(),
        )


class StopRequest(BaseModel):
    model_config = _CLOSED

    delay_s: Annotated[float, Field(ge=0, le=MAX_STOP_DELAY_S)] = 0


class Notification(BaseModel):
    model_config = _CLOSED

    title: Annotated[str, Field(min_length=1, max_length=MAX_NOTIFICATION_TITLE)]
    text: Annotated[str, Field(max_length=MAX_NOTIFICATION_TEXT)]


class LogLine(BaseModel):
    model_config = _CLOSED

    text: Annotated[str, Field(min_length=1, max_length=MAX_LINE_LENGTH)]


def as_text(said: object) -> str | None:
    """What a client says about itself, as text that JSON can hold. The
    websocket doesn't check it."""
    if said is None:
        return None
    return str(said).encode("utf-8", "replace").decode("utf-8")


class ConnectedClient(BaseModel):
    """A client that said who it is over a websocket, of v2 (join_clients) or of v1.
    A v1 client can leave out its name, so it can be null."""

    model_config = _CLOSED

    id: str
    name: str | None
    client_type: ClientType
    ip: str | None
    connected_at: AwareDatetime | None

    @classmethod
    def all(cls) -> list[Self]:
        return [
            cls(
                id=client_id,
                name=as_text(client["name"]),
                client_type=client["type"],
                ip=client["ip"],
                connected_at=None
                if client["connected_at"] is None
                else datetime.datetime.fromtimestamp(client["connected_at"], UTC),
            )
            for client_id, client in WebsocketConnection.get_all_clients_metadata().items()
        ]


class SerialPort(BaseModel):
    """A serial port, by the name that com_port in a device's config takes."""

    model_config = _CLOSED

    id: str

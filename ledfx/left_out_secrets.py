"""Exported configs without their secrets, and what an import does about them.
A change of an address asks for them again by the same rule (secrets_to_send_again).

leave_out_secrets takes the secrets out of a config about to be exported, and
marks each device and integration it took some from:

    {"id": "mqtt", "type": "mqtt", "config": {...},
     "secrets_left_out": ["password"]}

put_back_secrets reads the marks of a config about to be imported. A secret
LedFx still has comes back; the others are named, for the user to enter again.
The mark is in the entry, not in a list by id, as a migration can change ids.

An address that someone typed with a login, such as mqtt://me:secret@broker,
is a secret too. The export has its host alone, and marks it. So does the URL
of a Sendspin server, which keeps its path only when that is the usual one:

    "sendspin_servers": {"kitchen": {"server_url": "ws://music.local/sendspin",
                                     "secrets_left_out": ["server_url"], ...}}

And so does the hub that has a Hue bridge's login (ledfx.configuration.hubs).
"""

import copy
import logging
from collections.abc import Mapping
from typing import Literal, NamedTuple

from pydantic import TypeAdapter, ValidationError

from ledfx.configuration.fields import secret_fields
from ledfx.configuration.hubs import KNOWN_BRIDGE
from ledfx.configuration.models import (
    DeviceEntry,
    HubEntry,
    IntegrationEntry,
    LedFxConfig,
)
from ledfx.configuration.plugin import PluginConfig
from ledfx.devices import Device
from ledfx.integrations import Integration
from ledfx.messages import Message, Sentence
from ledfx.utilities.security_utils import (
    address_without_login,
    ws_url_has_login_or_token,
    ws_url_without_login,
    ws_url_without_secrets,
)

_LOGGER = logging.getLogger(__name__)

Section = Literal["devices", "integrations", "sendspin_servers"]
PluginSection = Literal["devices", "integrations"]
RawEntry = dict[str, object]

MARK = "secrets_left_out"
# The settings that say where a device or integration sends its secrets.
ADDRESS_SETTINGS = frozenset({"ip_address"})
PORT_SETTINGS = frozenset({"port", "udp_port"})


class SecretsToEnter(NamedTuple):
    """The settings of an imported device, integration or Sendspin server that
    the file left out and LedFx could not put back."""

    section: Section
    id: str
    type: str
    settings: tuple[str, ...]


def leave_out_secrets(config: dict[str, object]) -> None:
    """Remove every secret from config, in place, and mark where. An address
    with a login becomes its host. Nothing says which settings of an unregistered
    type are secret, so all of its go."""
    for section in _SECTIONS:
        for entry in _entries(config, section):
            settings = _settings(entry)
            model = _config_model(section, entry)
            secrets = settings.keys() if model is None else secret_fields(model)
            left_out = [name for name in secrets if _is_set(settings, name)]
            hosts = _hosts_of_logins({} if model is None else settings)
            if left_out or hosts:
                entry["config"] = {
                    name: hosts.get(name, value)
                    for name, value in settings.items()
                    if model is not None and name not in left_out
                }
                entry[MARK] = sorted([*left_out, *hosts])
    for hub in _hubs(config):
        left_out = _login_settings(hub)
        if left_out:
            hub["login"] = None
            hub[MARK] = left_out
    for server in _servers(config).values():
        url = server.get("server_url")
        if isinstance(url, str) and url != (shown := ws_url_without_secrets(url)):
            server["server_url"] = shown
            server[MARK] = ["server_url"]


def put_back_secrets(
    config: dict[str, object], stored: LedFxConfig
) -> list[SecretsToEnter]:
    """Remove the marks from config, in place, and give each marked entry the
    secrets that stored has for it. Returns what is still to be entered.

    A stored secret only comes back to the destination it was stored for: the
    same id, type and address, and over TLS where it went over TLS. A file from
    someone else can't make LedFx send it anywhere else. A hub counts as the same
    too when a device of the same id is behind it: a file from before the hubs has
    only the devices' ids."""
    to_enter = _put_back_logins(config, stored)
    for section in _SECTIONS:
        for entry in _entries(config, section):
            left_out = _take_mark(entry)
            if not left_out:
                continue
            stored_entry = _stored(stored, section, entry)
            _put_back(entry, _config_model(section, entry), stored_entry, left_out)
            settings = _settings(entry)
            lost = _logins_lost(stored_entry, settings)
            missing = tuple(
                name for name in left_out if not _is_set(settings, name) or name in lost
            )
            if missing:
                to_enter.append(
                    SecretsToEnter(
                        section, str(entry["id"]), str(entry["type"]), missing
                    )
                )
                _LOGGER.warning(
                    "The imported config has no %r for %r in %s: enter it again.",
                    ", ".join(missing),
                    entry["id"],
                    section,
                )
    for server_id, server in _servers(config).items():
        if not _take_mark(server):
            continue
        url = server.get("server_url")
        server_there = stored.sendspin_servers.get(server_id)
        own = "" if server_there is None else server_there.server_url
        # An export of a development version of LedFx 3.0.0 kept the path.
        if own != url and url in (
            ws_url_without_secrets(own),
            ws_url_without_login(own),
        ):
            server["server_url"] = own
        elif isinstance(url, str) and ws_url_has_login_or_token(url):
            pass  # someone put a login into the file: it is the one to use
        else:
            to_enter.append(
                SecretsToEnter(
                    "sendspin_servers", server_id, "sendspin", ("server_url",)
                )
            )
            _LOGGER.warning(
                "The imported config has only a part of the server_url of Sendspin "
                "server %r: enter it again.",
                server_id,
            )
    return to_enter


def keep_known_bridges(config: dict[str, object], stored: LedFxConfig) -> None:
    """A hub of an imported config, in place, that has the address and login of one of
    LedFx's is behind the same bridge: v1's export doesn't say which one that is. A
    hub with another login, or with a bridge of its own in the file, is left alone."""
    for own in stored.hubs:
        if own.certificate is not None:
            for hub in _hubs(config):
                if hub.get("certificate") is None and _is_same_login(hub, own):
                    hub.update(own.model_dump(include=KNOWN_BRIDGE))


_SECTIONS: tuple[PluginSection, ...] = ("devices", "integrations")


def _put_back_logins(
    config: dict[str, object], stored: LedFxConfig
) -> list[SecretsToEnter]:
    """Give the marked hubs their logins back. For a login that LedFx doesn't
    have, each device behind the hub is named."""
    to_enter: list[SecretsToEnter] = []
    for hub in _hubs(config):
        left_out = _take_mark(hub)
        if not left_out:
            continue
        behind = [
            str(device["id"])
            for device in _entries(config, "devices")
            if device.get("hub_id") == hub["id"]
        ]
        if not _login_settings(hub):
            own = _stored_hub(stored, hub, behind)
            hub["login"] = None
            if own is not None and own.login is not None:
                hub["login"] = own.login.model_dump()
                # The bridge that the login is for.
                hub["bridge_id"] = own.bridge_id
                hub["certificate"] = own.certificate
        has = _login_settings(hub)
        missing = tuple(name for name in left_out if name not in has)
        if missing:
            to_enter += [
                SecretsToEnter("devices", device_id, str(hub["type"]), missing)
                for device_id in behind
            ]
            _LOGGER.warning(
                "The imported config has no login for the bridge at %r: pair it again.",
                hub.get("address"),
            )
    return to_enter


def _stored_hub(
    stored: LedFxConfig, hub: RawEntry, behind: list[str]
) -> HubEntry | None:
    """The hub that LedFx has for hub, at the place where the file has it. None
    when its devices have several there: one can't have the login of another."""
    there = {
        own.id: own
        for own in stored.hubs
        if (own.type, own.address, own.port)
        == (hub["type"], hub.get("address"), hub.get("port"))
    }
    same = there.get(str(hub["id"]))
    if same is not None:
        return same
    behind_hubs = {device.hub_id for device in stored.devices if device.id in behind}
    owners = [own for hub_id, own in there.items() if hub_id in behind_hubs]
    return owners[0] if len(owners) == 1 else None


def _hubs(config: Mapping[str, object]) -> list[RawEntry]:
    """The hubs of config that have an id and a type."""
    hubs = config.get("hubs")
    if not isinstance(hubs, list):
        return []
    return [
        hub
        for hub in hubs
        if isinstance(hub, dict)
        and isinstance(hub.get("id"), str)
        and isinstance(hub.get("type"), str)
    ]


def _is_same_login(hub: RawEntry, own: HubEntry) -> bool:
    """Whether hub has the address and login of own."""
    login = hub.get("login")
    if not isinstance(login, dict) or own.login is None:
        return False
    is_same_place = (hub["type"], hub.get("address")) == (own.type, own.address)
    return is_same_place and all(
        login.get(name) == value for name, value in own.login.model_dump().items()
    )


def _login_settings(hub: RawEntry) -> list[str]:
    """The names of what a hub's login has."""
    login = hub.get("login")
    if not isinstance(login, dict):
        return []
    return sorted(name for name in login if _is_set(login, name))


def _servers(config: Mapping[str, object]) -> dict[str, RawEntry]:
    """The Sendspin servers of config, those that are a dict."""
    servers = config.get("sendspin_servers")
    if not isinstance(servers, dict):
        return {}
    return {
        server_id: server
        for server_id, server in servers.items()
        if isinstance(server, dict)
    }


def _logins_lost(
    stored: DeviceEntry | IntegrationEntry | None, settings: Mapping[str, object]
) -> set[str]:
    """The addresses that had a login in stored, and have another value in
    settings: a changed destination, to which the login does not go."""
    if stored is None:
        return set()
    return {
        name
        for name in _hosts_of_logins(stored.config)
        if settings.get(name) != stored.config[name]
    }


def _hosts_of_logins(settings: Mapping[str, object]) -> dict[str, str]:
    """The host of each address in settings that may have a login in it."""
    hosts = {
        name: address_without_login(address)
        for name in ADDRESS_SETTINGS
        if isinstance(address := settings.get(name), str)
    }
    return {name: host for name, host in hosts.items() if host != settings[name]}


def _put_back(
    entry: RawEntry,
    model: type[PluginConfig] | None,
    stored: DeviceEntry | IntegrationEntry | None,
    left_out: list[str],
) -> None:
    if stored is None:
        return
    settings = _settings(entry)
    if not settings:
        # The file has nothing to mix the stored settings with.
        entry["config"] = copy.deepcopy(stored.config)
        return
    # The stored address, where the file has the host that the export made of it.
    hosts = _hosts_of_logins(stored.config)
    settings = settings | {
        name: stored.config[name]
        for name in left_out
        if name in hosts and settings.get(name) == hosts[name]
    }
    if model is None or not _same_destination(model, settings, stored.config):
        return
    secrets = secret_fields(model)
    entry["config"] = settings | {
        name: stored.config[name]
        for name in left_out
        if name in secrets and name in stored.config and not _is_set(settings, name)
    }


def _same_destination(
    model: type[PluginConfig],
    settings: Mapping[str, object],
    stored: Mapping[str, object],
) -> bool:
    """Whether both name the same destination. False for a type without one that
    LedFx knows."""
    return (
        bool(destination_settings(model))
        and why_secrets_stay(model, settings, stored) is None
    )


_TLS_IS_OFF = Sentence(
    "secret_needed_tls_off", "Enter the {secret} again, because TLS is now off"
)
_ADDRESS_CHANGED = Sentence(
    "secret_needed_address_changed",
    "Enter the {secret} again, because the address or port has changed",
)


def why_secrets_stay(
    model: type[PluginConfig],
    settings: Mapping[str, object],
    stored: Mapping[str, object],
) -> Sentence | None:
    """Why the secrets of stored are not for settings, as what to say of each:
    these name another destination, compared as it is written, or switch TLS off.
    None when neither is so."""
    if _tls_is_on(stored) and not _tls_is_on(settings):
        return _TLS_IS_OFF
    if any(
        settings.get(name) != stored.get(name) for name in destination_settings(model)
    ):
        return _ADDRESS_CHANGED
    return None


def _tls_is_on(settings: Mapping[str, object]) -> bool:
    """As LedFx reads the setting: "true" and 1, in a file that someone wrote,
    are on too. A value that it can't read is the default, off."""
    try:
        return TypeAdapter(bool).validate_python(settings.get("tls", False))
    except ValidationError:
        return False


def secrets_to_send_again(
    stored: PluginConfig, changes: Mapping[str, object]
) -> dict[str, Message]:
    """The secrets of stored that such a change of its settings has to bring along,
    each with a sentence for people that says why. A stored secret goes only to
    the address it was entered for. One that changes has, also an empty one, is
    the one to use."""
    settings = stored.as_dict(mode="json")
    # A client is shown the host of an address with a login, and may send that.
    settings |= _hosts_of_logins(settings)
    reason = why_secrets_stay(type(stored), {**settings, **changes}, settings)
    if reason is None:
        return {}
    return {
        name: reason(secret=name)
        for name in sorted(secret_fields(type(stored)))
        if name not in changes and _is_set(settings, name)
    }


def destination_settings(model: type[PluginConfig]) -> set[str]:
    """The settings of a type that say where it sends its secrets. None for one
    without an address that LedFx knows: its ports alone say too little."""
    names = set(model.model_fields)
    if not names & ADDRESS_SETTINGS:
        return set()
    return names & (ADDRESS_SETTINGS | PORT_SETTINGS)


def _entries(config: Mapping[str, object], section: PluginSection) -> list[RawEntry]:
    """The entries of a section that have an id, a type and settings. The
    others are for the config's validation to refuse."""
    stored = config.get(section)
    if not isinstance(stored, list):
        return []
    return [
        entry
        for entry in stored
        if isinstance(entry, dict)
        and isinstance(entry.get("id"), str)
        and isinstance(entry.get("type"), str)
        and isinstance(entry.get("config"), dict)
    ]


def _settings(entry: RawEntry) -> dict[str, object]:
    """The config of an entry from _entries."""
    config = entry["config"]
    return config if isinstance(config, dict) else {}


def _config_model(section: PluginSection, entry: RawEntry) -> type[PluginConfig] | None:
    """The settings model of the entry's type, or None when the type is not
    registered (its module is gone)."""
    registry = (Device if section == "devices" else Integration).registry()
    plugin = registry.get(str(entry["type"]))
    return None if plugin is None else plugin.config_model()


def _stored(
    config: LedFxConfig, section: PluginSection, entry: RawEntry
) -> DeviceEntry | IntegrationEntry | None:
    """The stored entry with the id and type of entry."""
    entries = config.devices if section == "devices" else config.integrations
    for stored in entries:
        if (stored.id, stored.type) == (entry["id"], entry["type"]):
            return stored
    return None


def _take_mark(entry: RawEntry) -> list[str]:
    """Remove the entry's mark. Returns the names in it."""
    mark = entry.pop(MARK, None)
    if not isinstance(mark, list):
        return []
    return [name for name in mark if isinstance(name, str)]


def _is_set(settings: Mapping[str, object], name: str) -> bool:
    return settings.get(name) not in (None, "")

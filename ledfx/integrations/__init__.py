# from abc import abstractmethod
# import numpy as np
# import requests
import asyncio
import copy
import logging
from collections.abc import Collection, Mapping, Sequence
from enum import IntEnum
from typing import TYPE_CHECKING, ClassVar, TypeVar

from ledfx.configuration.models import IntegrationEntry
from ledfx.configuration.plugin import PluginConfig, TypedConfig
from ledfx.devices.addresses import ADDRESS_NOT_USABLE
from ledfx.errors import Conflict, Invalid, NotFound, ensure_writable
from ledfx.events import Event, Resource, ResourceChange, ResourceChangedEvent
from ledfx.ids import IdKind, new_id
from ledfx.loop_thread import (
    Generation,
    GenerationTicket,
    assert_loop_thread,
    start_on_loop,
)
from ledfx.messages import Message, Sentence, Told
from ledfx.names import ensure_unique_name, name_and_id, stored_name_and_id
from ledfx.trouble import (
    CONNECTION_LOST,
    NOT_CONNECTED,
    Trouble,
    TroubleCode,
    trouble_after_failure,
)
from ledfx.utils import BaseRegistry, RegistryLoader

if TYPE_CHECKING:
    from ledfx.scenes import SceneManager

_LOGGER = logging.getLogger(__name__)

# What an integration keeps in its entry of config.json.
StoredData = list[object] | dict[str, object]


# Seconds each integration gets to close its connection as LedFx stops. QLC+
# alone waits up to 5 for the answer to its close.
CLOSE_TIMEOUT = 6


class Status(IntEnum):
    DISCONNECTED = 0
    CONNECTED = 1
    DISCONNECTING = 2
    CONNECTING = 3


# For the log, when it can't name the host (see Integration.address).
HOST_NOT_SHOWN = "the address in its settings"
_NOT_A_HOST_NAME = Sentence(
    "address_not_a_host_name", "{address} is not the name of a host."
)


def told_of(address: str | None, sentence: Sentence) -> Message:
    """sentence about the address of an integration. Without an address to show,
    as a login may be in it, it is a sentence that names none: nothing answers at
    such an address."""
    if address is None:
        return ADDRESS_NOT_USABLE
    return sentence(address=address)


class NotAHostName(Exception):
    """The address of an integration can't be the name of a host: a part of it
    is empty or too long."""


def check_host_name(host: str) -> None:
    """Raise NotAHostName where a look-up of host would raise a UnicodeError."""
    try:
        host.encode("idna")
    except UnicodeError:
        raise NotAHostName from None


@BaseRegistry.no_registration
class Integration(BaseRegistry):
    # Every registered integration sets these four. v1 shows the first two, which
    # stay as they are, and v2 the others.
    NAME: ClassVar[str]
    DESCRIPTION: ClassVar[str]
    TITLE: ClassVar[str]  # what people call it
    SUMMARY: ClassVar[str]  # what they get from it, in one sentence
    # Whether it does its work without a client's help. If not, SUMMARY says why.
    WORKS_BY_ITSELF: ClassVar[bool] = True
    beta = True  # Over ride in child classes to publish
    config = TypedConfig(PluginConfig)

    def __init__(self, ledfx, config, active, data):
        self._ledfx = ledfx
        self._config = config
        self._active = active
        self._data = data
        self._status = Status.DISCONNECTED
        self._trouble: Trouble | None = None  # see trouble
        self._activations = Generation()
        self._retired = False  # set by retire

    def __del__(self):
        if self._active:
            start_on_loop(self._ledfx.loop, self.deactivate())

    async def activate(self):
        _LOGGER.info("Activating %s integration", getattr(self.config, "name"))  # noqa: B009 - declared by subclasses
        self._active = True
        self._set_status(Status.CONNECTING)
        activation = self._activations.next()
        start_on_loop(self._ledfx.loop, self._connect_if_still_active(activation))

    @classmethod
    def unusable_settings(cls, config: Mapping[str, object]) -> dict[str, Told]:
        """Why some settings can never work, by their names: a sentence for
        people each. config must be valid for the type.

        The manager refuses them when somebody enters them. An integration that
        config.json has with one still loads; it does not connect, and says why.
        None by default."""
        return {}

    async def _connect_if_still_active(self, activation: GenerationTicket) -> None:
        """What activate() starts. By the time it runs, the integration may
        have been switched off or deleted, or LedFx may be stopping, and it must
        not connect after that. Switched off and on again, only the newest
        activation connects."""
        await self.before_connecting()
        if not self._active or self._retired or not activation.is_current():
            return
        unusable = list(self.unusable_settings(self._config.as_dict()).values())
        if unusable:
            _LOGGER.warning(
                "%s does not connect: %s", name_and_id(self.name, self.id), unusable[0]
            )
            self._give_up(TroubleCode.SETTINGS, unusable[0])
            return
        try:
            await self.connect()
        except NotAHostName:
            _LOGGER.warning(
                "The address of %s is not the name of a host",
                name_and_id(self.name, self.id),
            )
            if activation.is_current():
                self._give_up(
                    TroubleCode.UNKNOWN_HOST, told_of(self.address, _NOT_A_HOST_NAME)
                )
        except Exception:
            if activation.is_current():  # else a newer one may be connected
                self._give_up(TroubleCode.OTHER, told_of(self.address, NOT_CONNECTED))
            raise

    async def deactivate(self):
        self._begin_deactivating()
        start_on_loop(self._ledfx.loop, self.disconnect())

    async def deactivate_and_wait(self) -> None:
        """Deactivate, and return once disconnected: the manager awaits it
        before it deletes the integration."""
        self._begin_deactivating()
        await self.disconnect()

    async def before_connecting(self) -> None:
        """Wait for what must end before this one connects. It can be switched
        off meanwhile, and then doesn't connect. Nothing by default."""

    def _begin_deactivating(self) -> None:
        _LOGGER.info("Deactivating %s integration", getattr(self.config, "name"))  # noqa: B009 - declared by subclasses
        self._active = False
        self._set_state(Status.DISCONNECTING, None)

    async def reconnect(self):
        _LOGGER.info("Reconnecting %s integration", getattr(self.config, "name"))  # noqa: B009 - declared by subclasses
        self._set_status(Status.DISCONNECTING)
        await self.disconnect()
        self._set_status(Status.CONNECTING)
        await self.connect()

    async def connect(self, msg=None):
        """
        Connect to the service: every integration overrides it. One that is
        connected when its connect ends calls await super().connect() last. One
        that hears of it later, as over MQTT, calls _show_connected then.
        """
        self._set_state(Status.CONNECTED, None)
        if msg:
            _LOGGER.info(msg)

    def _show_connected(self, connected: bool) -> None:
        """Loop only: the service accepted the connection, or the connection
        is lost and being tried again. Changes nothing while the integration
        is being switched off."""
        if connected and self._status == Status.CONNECTING:
            self._set_state(Status.CONNECTED, None)
        elif not connected and self._status == Status.CONNECTED:
            reason = told_of(self.address, CONNECTION_LOST)
            self._set_state(
                Status.CONNECTING,
                trouble_after_failure(self._trouble, reason, TroubleCode.LOST),
            )

    def _failed(self, code: TroubleCode, reason: Told) -> None:
        """Loop only: it could not connect, or lost its connection. reason is
        a sentence for people, never an exception's text (see Trouble). A
        failure that comes after it was switched off changes nothing."""
        if self._active:
            self._set_state(
                self._status, trouble_after_failure(self._trouble, reason, code)
            )

    def _give_up(self, code: TroubleCode, reason: Told) -> None:
        """Loop only: it could not connect, and does not try again."""
        if self._active:
            self._set_state(
                Status.DISCONNECTED, trouble_after_failure(self._trouble, reason, code)
            )

    def _shown_address(self) -> str:
        """The address in the log."""
        return self.address or HOST_NOT_SHOWN

    def retire(self) -> None:
        """LedFx is stopping: open no connection from now on. One opened after
        close_all_connections would outlive an in-place restart."""
        self._retired = True

    def release(self) -> None:
        """Let go of what outlives the connection: the manager has dropped this
        instance, after a delete or for one with other settings. Nothing by
        default."""

    def on_removed(self) -> None:
        """The manager has removed it, and it is about to stop. Nothing by
        default."""

    async def on_delete(self) -> None:
        """Clean up what the integration left outside LedFx. The manager
        awaits it once the integration is deleted and stopped. Nothing by
        default."""

    @classmethod
    def with_ids(cls, integration_id: str, data: StoredData) -> StoredData:
        """data from config.json, with an id for each of its entries that
        lacks one: for a type whose entries have ids. The same data always
        gets the same ids. Every other type's data is as it should be."""
        return data

    @classmethod
    def with_scene_ids(cls, data: StoredData, scenes: "SceneManager") -> StoredData:
        """data from config.json, with the id of each scene that it names.
        For a type whose older versions stored names. Every other type's data
        is as it should be."""
        return data

    def entries_for_scene(self, scene_id: str) -> list[str]:
        """The ids of what forget_scene drops: a song trigger's, an event
        listener's. None by default."""
        return []

    def entries_for_virtual(self, virtual_id: str) -> list[str]:
        """The ids of what the integration keeps for a virtual, and goes on
        keeping once that is deleted: a DMX mapping's. None by default."""
        return []

    def uses_device(self, device_id: str) -> bool:
        """Whether the device's removal changes what it does. None's by default."""
        return False

    def forget_device(self, device_id: str) -> bool:
        """Take a deleted device out of its settings. Returns whether they named it;
        the manager then stores them. Nothing by default."""
        return False

    def forget_scene(self, scene_id: str) -> bool:
        """Drop what the integration's data keeps for a deleted scene.
        Returns whether there was any; the manager then stores the data.
        Nothing by default."""
        return False

    async def disconnect(self, msg=None):
        """
        Disconnect from the service: every integration overrides it, and
        calls await super().disconnect() once disconnected.
        A connect() that fails for good must call _give_up: this leaves the
        status of an integration that is switched on alone.
        """
        if not self._active:  # else switched on again meanwhile
            self._set_status(Status.DISCONNECTED)
        if msg:
            _LOGGER.info(msg)

    @property
    def name(self) -> str:
        return getattr(self.config, "name")  # noqa: B009 - declared by subclasses

    @classmethod
    def name_in(cls, config: Mapping[str, object]) -> str:
        """The name config gives an integration of this type: every type's
        config declares one. config must be valid for the type."""
        typed_config = cls.config_model().model_validate(config)
        return getattr(typed_config, "name")  # noqa: B009 - declared by subclasses

    @property
    def description(self):
        return getattr(self.config, "description")  # noqa: B009 - declared by subclasses

    @property
    def status(self):
        return self._status

    @property
    def status_in_v1(self) -> Status:
        return self.status

    def _set_status(self, status: Status) -> None:
        """Change the status, and keep the trouble."""
        self._set_state(status, self._trouble)

    def _set_state(self, status: Status, trouble: Trouble | None) -> None:
        """Change the status and the trouble, and say so once. One that was
        deleted or replaced says nothing as it stops: its id is gone, or names
        another."""
        if (status, trouble) == (self._status, self._trouble):
            return
        self._status = status
        self._trouble = trouble
        if self._ledfx.integrations.get(self.id) is self:
            self._ledfx.events.fire_event(
                ResourceChangedEvent(Resource.INTEGRATION, self.id)
            )

    @property
    def address(self) -> str | None:
        """The host it connects to, for people to read (host_for_people). None
        when it connects to none, or when the host can't be told from a login."""
        return None

    @property
    def trouble(self) -> Trouble | None:
        """Why an integration that is switched on is not connected, in a
        sentence for people, and since when. None until something has failed,
        while it is connected, and while it is switched off."""
        return self._trouble

    @property
    def active(self):
        return self._active

    @property
    def data(self):
        return self._data

    @property
    def stored_data(self):
        """The data as config.json keeps it (data may add display fields)."""
        return self._data


_OneType = TypeVar("_OneType", bound=Integration)


class IntegrationManager(RegistryLoader[Integration]):
    """The running integrations, and the owner of their stored entries
    (config.integrations). Its commands change both, are refused in safe
    mode, and save when made."""

    PACKAGE_NAME = "ledfx.integrations"

    def __init__(self, ledfx):
        super().__init__(ledfx, Integration, self.PACKAGE_NAME)

        self._retired = False  # LedFx is stopping: see Integration.retire
        # The deleted integrations that still stop or clean up, each with the
        # event that says it is done.
        self.being_removed: dict[Integration, asyncio.Event] = {}

        def on_shutdown(e):
            self._retired = True
            for integration in self.values():
                integration.retire()

        self._ledfx.events.add_listener(on_shutdown, Event.LEDFX_SHUTDOWN)

    def create_from_config(self, config: list[IntegrationEntry]) -> None:
        assert_loop_thread(self._ledfx.loop)
        for integration in config:
            shown = stored_name_and_id(integration.config, integration.id)
            _LOGGER.debug("Loading integration from config: %s", shown)
            try:
                if integration.type in self.types():
                    integration_class = self.get_class(integration.type)
                    integration.data = integration_class.with_scene_ids(
                        integration_class.with_ids(integration.id, integration.data),
                        self._ledfx.scenes,
                    )
                self._ledfx.integrations.create(
                    id=integration.id,
                    type=integration.type,
                    active=integration.active,
                    config=integration.config,
                    # A copy: the plugin mutates its data, and only its API
                    # writes it back to the entry.
                    data=copy.deepcopy(integration.data),
                    ledfx=self._ledfx,
                    lenient=self._ledfx.config_store.quarantine,
                    lenient_entry=integration,
                )
            except Exception as e:  # noqa: BLE001
                _LOGGER.warning("Failed to load integration: %s", e)

    async def set_active(self, integration_id: str, active: bool) -> None:
        """Switch an integration on or off, and store that. One that is on
        already keeps its connection.

        Raises NotFound when there is no such integration, or when it is
        removed or updated while it stops, and Conflict when it could not be
        loaded."""
        ensure_writable(self._ledfx)
        integration = self.get_or_raise(integration_id)
        if active and not integration.active:
            await integration.activate()
        elif integration.active and not active:
            await integration.deactivate()
        # While it stopped, it may have been removed or updated.
        if self.get(integration_id) is not integration:
            raise NotFound("Integration", integration_id)
        entry = self._entry(integration_id)
        if entry is not None:
            entry.active = integration.active  # or switched again
        self._save_change(integration_id)

    def add(self, integration_type: str, config: Mapping[str, object]) -> Integration:
        """Create an integration of integration_type, switched off, and store
        it under a new id. config must already be valid for the type.

        Raises Invalid when the name is blank, and Conflict when another
        integration has it, ignoring case and surrounding spaces; nothing is
        created then."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        integration_class = self._class_or_raise(integration_type)
        self._check_name(integration_class.name_in(config))
        self._check_settings(integration_class, config)
        # Also one that LedFx could not load has an entry.
        taken_ids = [entry.id for entry in self._ledfx.config.integrations]
        integration = self._create_switched_off(
            new_id(IdKind.INTEGRATION, taken_ids), integration_type, config, data=None
        )
        entry = {
            "id": integration.id,
            "type": integration.type,
            "active": integration.active,
            "config": integration.config.as_dict(),
        }
        if integration.stored_data is not None:
            entry["data"] = integration.stored_data
        self._ledfx.config.integrations.append(IntegrationEntry.model_validate(entry))
        self._save_change(integration.id)
        return integration

    async def update(
        self,
        integration_id: str,
        config: Mapping[str, object],
        *,
        active: bool | None = None,
    ) -> Integration:
        """Give an integration a new config, and store it. The integration is
        rebuilt with its stored data (QLC+ events, Spotify triggers), and
        switched on or off as active says; None keeps what is stored. config
        must already be valid for the integration's type.

        Raises NotFound when there is no such integration, or when it is
        removed or updated again while the old instance stops, and Conflict
        when it could not be loaded, or when config renames it to another
        integration's name (nothing changes then)."""
        ensure_writable(self._ledfx)
        old_integration = self.get_or_raise(integration_id)
        new_name = old_integration.name_in(config)
        self._check_name(new_name, renamed=old_integration)
        self._check_settings(
            type(old_integration), config, stored=old_integration.config.as_dict()
        )
        # Stop the old instance now rather than whenever it is collected.
        if old_integration.active:
            await old_integration.deactivate()
        # While it stopped, it may have been removed, updated again or
        # switched off, and another integration may have taken the name.
        if self.get(integration_id) is not old_integration:
            raise NotFound("Integration", integration_id)
        entry = self._entry(integration_id)
        stored_as_active = entry is not None and entry.active
        try:
            self._check_name(new_name, renamed=old_integration)
        except Conflict:
            if stored_as_active:
                await old_integration.activate()
            raise
        self.destroy(integration_id)
        old_integration.release()
        integration = self._create_switched_off(
            integration_id,
            old_integration.type,
            config,
            data=None if entry is None else copy.deepcopy(entry.data),
        )
        switch_on = stored_as_active if active is None else active
        if switch_on:
            await integration.activate()
        if entry is not None:
            entry.config = dict(config)
            entry.active = switch_on
        self._save_change(integration_id)
        return integration

    def _check_name(self, name: str, renamed: Integration | None = None) -> None:
        """Conflict (loc body.config.name) when another integration is
        called name, ignoring case and surrounding spaces. renamed is the
        integration being updated, which may keep its name or change its
        case, or None for a new one."""
        names = {integration.id: integration.name for integration in self.values()}
        renamed_id = None if renamed is None else renamed.id
        ensure_unique_name("integration", name, names, exclude_id=renamed_id)

    def _check_settings(
        self,
        integration_class: type[Integration],
        config: Mapping[str, object],
        stored: Mapping[str, object] | None = None,
    ) -> None:
        """Raise Invalid (loc body.config.<name>) for a setting that can never
        work. One that keeps its value from stored blocks no other change."""
        for name, reason in integration_class.unusable_settings(config).items():
            if stored is None or config[name] != stored[name]:
                raise Invalid(reason, loc=("body", "config", name))

    async def remove(self, integration_id: str) -> None:
        """Delete an integration and its stored entry, also one that could not
        be loaded.

        Raises NotFound when there is no such integration."""
        ensure_writable(self._ledfx)
        integration = self.get(integration_id)
        if integration is None and self._entry(integration_id) is None:
            raise NotFound("Integration", integration_id)
        # Unregistered and its entry removed in one step, before anything
        # awaits: while it stops, nothing can switch it back on, and an
        # integration added meanwhile under the freed id keeps its own
        # entry. The stop and clean-up below touch only this instance.
        if integration is not None:
            self.destroy(integration_id)
            integration.release()
        self._ledfx.config.integrations = [
            entry
            for entry in self._ledfx.config.integrations
            if entry.id != integration_id
        ]
        self._save_change(integration_id, "removed")
        if integration is None:
            return
        done = self.being_removed[integration] = asyncio.Event()
        try:
            integration.on_removed()
            if integration.active:
                await integration.deactivate_and_wait()
            await integration.on_delete()
        finally:
            del self.being_removed[integration]
            done.set()

    def entries_for_scene(self, scene_id: str) -> dict[str, list[str]]:
        """The ids of what each integration drops when the scene is deleted, by
        the integration's id. Those that keep nothing for it are left out."""
        entries = {
            integration.id: integration.entries_for_scene(scene_id)
            for integration in self.values()
        }
        return {integration_id: ids for integration_id, ids in entries.items() if ids}

    def entries_for_virtuals(self, virtual_ids: Sequence[str]) -> dict[str, list[str]]:
        """The ids of what each integration keeps for these virtuals, by the
        integration's id. Those that keep nothing for them are left out."""
        entries = {
            integration.id: [
                entry_id
                for virtual_id in virtual_ids
                for entry_id in integration.entries_for_virtual(virtual_id)
            ]
            for integration in self.values()
        }
        return {integration_id: ids for integration_id, ids in entries.items() if ids}

    def using_devices(self, device_ids: Collection[str]) -> list[str]:
        """The ids of the integrations that use one of these devices."""
        return [
            integration.id
            for integration in self.values()
            if any(map(integration.uses_device, device_ids))
        ]

    def forget_device(self, device_id: str) -> None:
        """Take a deleted device out of the settings that name it, and store them."""
        assert_loop_thread(self._ledfx.loop)
        for integration in list(self.values()):
            if integration.forget_device(device_id):
                entry = self._entry(integration.id)
                if entry is not None:
                    entry.config = integration.config.as_dict()
                self._save_change(integration.id)

    def forget_scene(self, scene_id: str) -> None:
        """Drop what each integration keeps for a deleted scene (Spotify's
        triggers, QLC+'s events), and store what changed."""
        assert_loop_thread(self._ledfx.loop)
        for integration in list(self.values()):
            if integration.forget_scene(scene_id):
                self.store_data(integration.id)

    def store_data(self, integration_id: str) -> None:
        """Store a copy of what an integration keeps in its data (QLC+ event
        listeners, Spotify song triggers) after it changed them.

        Raises NotFound when there is no such integration."""
        assert_loop_thread(self._ledfx.loop)
        ensure_writable(self._ledfx)
        integration = self.get_or_raise(integration_id)
        entry = self._entry(integration_id)
        if entry is not None:
            entry.data = copy.deepcopy(integration.stored_data)
        self._save_change(integration_id)

    def _create_switched_off(
        self,
        integration_id: str,
        integration_type: str,
        config: Mapping[str, object],
        data: list[object] | dict[str, object] | None,
    ) -> Integration:
        """A new running integration, not yet active. Raises NotFound for an
        unregistered type."""
        integration = self.create(
            id=integration_id,
            type=integration_type,
            active=False,
            config=config,
            data=data,
            ledfx=self._ledfx,
        )
        if integration is None:
            raise NotFound("Integration type", integration_type)
        if self._retired:
            integration.retire()
        return integration

    def _class_or_raise(self, integration_type: str) -> type[Integration]:
        """The class registered for integration_type. Raises NotFound for
        an unregistered type."""
        if integration_type not in self.types():
            raise NotFound("Integration type", integration_type)
        return self.get_class(integration_type)

    def get_or_raise(self, integration_id: str) -> Integration:
        """The integration; NotFound when there is none, and Conflict when it
        is stored but could not be loaded (not_loaded)."""
        integration = self.get(integration_id)
        if integration is not None:
            return integration
        if self._entry(integration_id) is not None:
            raise Conflict(
                Message("integration_not_loaded", "The integration could not be loaded")
            )
        raise NotFound("Integration", integration_id)

    def not_loaded(self) -> list[IntegrationEntry]:
        """The stored integrations that LedFx could not load: their type is not
        there any more, or their settings are unusable."""
        return [
            entry
            for entry in self._ledfx.config.integrations
            if self.get(entry.id) is None
        ]

    def get_of_type(
        self, integration_id: str, integration_class: type[_OneType]
    ) -> _OneType:
        """The integration with this id, when it is an integration_class.
        Raises NotFound when there is none, or it is of another type."""
        integration = self.get(integration_id)
        if not isinstance(integration, integration_class):
            raise NotFound(
                "Integration",
                integration_id,
                of_v1=f"{integration_class.__name__} integration",
            )
        return integration

    def loaded_of_type(
        self, integration_id: str, integration_class: type[_OneType]
    ) -> _OneType:
        """As get_of_type, but Conflict when the integration is stored and
        could not be loaded."""
        self.get_or_raise(integration_id)
        return self.get_of_type(integration_id, integration_class)

    def _entry(self, integration_id: str) -> IntegrationEntry | None:
        """The stored entry of an integration, if it has one."""
        for entry in self._ledfx.config.integrations:
            if entry.id == integration_id:
                return entry
        return None

    def _save_change(
        self, integration_id: str, change: ResourceChange = "changed"
    ) -> None:
        """Save, and say which integration changed."""
        self._ledfx.config_store.request_save()
        self._ledfx.events.fire_event(
            ResourceChangedEvent(Resource.INTEGRATION, integration_id, change)
        )

    async def close_all_connections(self) -> None:
        """Switch off every active integration, all at the same time: LedFx's
        stop waits only a moment and then cancels what is still closing, so none
        may wait for another."""
        await asyncio.gather(
            *(
                self._close_connection(integration)
                for integration in self.values()
                if integration.active
            )
        )

    async def _close_connection(self, integration: Integration) -> None:
        """Switch integration off, giving up after CLOSE_TIMEOUT seconds."""
        try:
            async with asyncio.timeout(CLOSE_TIMEOUT):
                await integration.deactivate_and_wait()
        except TimeoutError:
            _LOGGER.warning(
                "%s did not close its connection within %s seconds",
                integration.name,
                CLOSE_TIMEOUT,
            )
        except Exception:  # the others must still close
            _LOGGER.exception("%s failed to close its connection", integration.name)

    async def activate_integrations(self):
        for integration in self.values():
            if integration.active:
                await integration.activate()

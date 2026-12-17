"""Shared ownership and publication lifecycle for synchronous packet senders."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from ledfx_senders import (
    ArtNetSender,
    DDPSender,
    OPCSender,
    OSCSender,
    UDPRealtimeSender,
)
from typing_extensions import override

from ledfx.devices import Device, NetworkedDevice, resolve_destination
from ledfx.loop_thread import Generation, GenerationTicket, apply_if_current
from ledfx.utils import BaseRegistry

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)


@BaseRegistry.no_registration
class NativePacketDevice(NetworkedDevice):
    def __init__(self, ledfx: LedFxCore, config: NetworkedDevice.Config) -> None:
        super().__init__(ledfx, config)
        self.device_lock = threading.RLock()
        self._sender: (
            ArtNetSender | DDPSender | OPCSender | OSCSender | UDPRealtimeSender | None
        ) = None
        self._destination = None
        # Advanced whenever the published sender changes: a lookup started
        # for an earlier sender is stale.
        self._sender_generation = Generation()
        self._requested = False

    @override
    @contextmanager
    def _config_update_context(self, config: dict[str, object]) -> Iterator[None]:
        with self.device_lock, super()._config_update_context(config):
            yield

    def _validate_configuration(self) -> None:
        raise NotImplementedError

    def _make_sender(
        self, destination: str
    ) -> ArtNetSender | DDPSender | OPCSender | OSCSender | UDPRealtimeSender:
        raise NotImplementedError

    def _replace(
        self,
        candidate: ArtNetSender
        | DDPSender
        | OPCSender
        | OSCSender
        | UDPRealtimeSender
        | None,
    ) -> None:
        old = self._sender
        self._sender = candidate
        self._sender_generation.next()
        if old is not None:
            old.close()

    @override
    def config_updated(self, config: object) -> None:
        with self.device_lock:
            if not self._output_changed():
                return
            self._validate_configuration()
            candidate = None
            if self._requested and self._destination is not None:
                candidate = self._make_sender(self._destination)
            self._replace(candidate)
            self._built_settings = self._output_settings()
            if self._requested and candidate is None:
                self._schedule_resolution()

    def _schedule_resolution(self) -> None:
        address = self.config.ip_address
        ticket = self._sender_generation.current()
        self._ledfx.loop.call_soon_threadsafe(
            lambda: self._ledfx.loop.create_task(self._resolve(address, ticket))
        )

    @override
    async def resolve_address(
        self, success_callback: Callable[[], object] | None = None
    ) -> None:
        with self.device_lock:
            address = self.config.ip_address
            ticket = self._sender_generation.current()
        await self._resolve(address, ticket, success_callback)

    async def _resolve(
        self,
        address: str,
        ticket: GenerationTicket,
        success_callback: Callable[[], object] | None = None,
    ) -> None:
        resolved = await apply_if_current(
            resolve_destination(self._ledfx.loop, self._ledfx.thread_executor, address),
            lock=self.device_lock,
            is_current=lambda: self._lookup_is_current(address, ticket),
            apply=self._use_destination,
            failure=ValueError,
            on_failure=self._mark_unresolved,
        )
        if resolved and success_callback is not None:
            success_callback()

    def _lookup_is_current(self, address: str, ticket: GenerationTicket) -> bool:
        """Whether a lookup of address, started in ticket's generation, may
        still be applied: no newer sender, and the address unchanged."""
        return ticket.is_current() and address == self.config.ip_address

    def _use_destination(self, destination: str) -> None:
        """Publish a resolved address, and a sender for it if one is wanted.
        The caller holds device_lock."""
        candidate = None
        if self._requested and (
            self._sender is None or destination != self._destination
        ):
            self._validate_configuration()
            candidate = self._make_sender(destination)
        # Publish only after construction succeeds, keeping the live sender
        # and DNS metadata consistent on candidate failure.
        self._destination = destination
        self._online = True
        if candidate is not None:
            self._replace(candidate)
            if not self.is_active():
                Device.activate(self)

    def _mark_unresolved(self, error: ValueError) -> None:
        """The address did not resolve. The caller holds device_lock."""
        self._online = False
        _LOGGER.warning("Device %s: %s", self.name, error)

    @override
    async def async_initialize(self) -> None:
        await self.resolve_address()

    @override
    def activate(self, *args: object, **kwargs: object) -> None:
        with self.device_lock:
            self._validate_configuration()
            self._requested = True
            if self._destination is None:
                self._schedule_resolution()
                return
            candidate = self._make_sender(self._destination)
            self._replace(candidate)
            self._online = True
            Device.activate(self)

    @override
    def deactivate(self) -> None:
        with self.device_lock:
            self._requested = False
            self._replace(None)
            Device.deactivate(self)

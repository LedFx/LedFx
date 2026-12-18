"""Shared ownership and publication lifecycle for synchronous packet senders."""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import TYPE_CHECKING

from ledfx_senders import (
    ArtNetSender,
    DDPSender,
    OPCSender,
    OSCSender,
    UDPRealtimeSender,
)
from typing_extensions import override

from ledfx.devices import Device, NetworkedDevice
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
        self._output_generation.next()
        if old is not None:
            old.close()

    @override
    def config_updated(self, config: object) -> None:
        super().config_updated(config)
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

    @property
    @override
    def _destination_lock(self) -> AbstractContextManager[object, bool | None]:
        return self.device_lock

    @override
    def _use_destination(self, destination: str) -> None:
        """Publish a resolved address, with a sender for it if one is wanted.
        The caller holds device_lock."""
        candidate = None
        if self._requested and (
            self._sender is None or destination != self._destination
        ):
            self._validate_configuration()
            candidate = self._make_sender(destination)
        # Publish only after construction succeeds, keeping the live sender
        # and DNS metadata consistent on candidate failure.
        super()._use_destination(destination)
        if candidate is not None:
            self._replace(candidate)
            if not self.is_active():
                Device.activate(self)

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

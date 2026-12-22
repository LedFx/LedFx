import logging
import timeit

from ledfx.effects.utils.get_info import WledInfo, get_info_async
from ledfx.events import Event, PhysicalLight, VirtualDiagEvent
from ledfx.utils import Teleplot

_LOGGER = logging.getLogger(__name__)


class Phy:
    def __init__(
        self,
        fps: int | None = None,
        ver: str | None = None,
        n: int | None = None,
        name: str | None = None,
        rssi: int | None = None,
        qual: int | None = None,
    ) -> None:
        """
        fps: fps of physical device
        ver: Version of the physical device
        n: Number of physical LEDs
        name: Name of the physical device
        rssi: RSSI of the physical device
        qual: Signal quality of the physical device
        """
        self.fps = fps
        self.ver = ver
        self.n = n
        self.name = name
        self.rssi = rssi
        self.qual = qual

    def __repr__(self):
        return repr(self.__dict__)

    def snapshot(self) -> PhysicalLight:
        return PhysicalLight(
            fps=self.fps,
            ver=self.ver,
            n=self.n,
            name=self.name,
            rssi=self.rssi,
            qual=self.qual,
        )


class LogSecHelper:
    def __init__(self, effect):
        self.effect = effect
        self.reset()

    def reset(self):
        self.frame = 0
        self.fps = 0
        self.last = 0
        self.r_total = 0.0
        self.r_min = 1.0
        self.r_max = 0.0
        self.phy = Phy()
        self.log = False
        self.diag = False
        self.current_time = timeit.default_timer()
        self.lasttime = int(self.current_time)

    def handle_info_response(self, data: WledInfo) -> None:
        """Keep and log a WLED's answer, unless the effect has stopped since."""
        virtual = self.effect._virtual if self.effect else None
        if virtual is None:
            return
        self.phy.fps = data.get("leds", {}).get("fps")
        self.phy.ver = data.get("ver")
        self.phy.n = data.get("leds", {}).get("count")
        self.phy.name = data.get("name")
        self.phy.rssi = data.get("wifi", {}).get("rssi")
        self.phy.qual = data.get("wifi", {}).get("signal")

        _LOGGER.info(
            "%s:%s wled info: %s",
            virtual.name,
            self.effect.name,
            self.phy,
        )

    def log_sec(self, current_time):
        self.current_time = current_time

        result = False
        if self.diag:
            nowint = int(self.current_time)
            if nowint != self.lasttime:
                self.fps = self.frame
                self.frame = 1  # this one, the first of the new second
                if self.effect._virtual and self.effect._virtual.is_device:
                    device_id = self.effect._virtual.is_device
                    device = self.effect._ledfx.devices.get(device_id)
                    if device and device.type == "wled":
                        get_info_async(
                            self.effect._ledfx.loop,
                            device._destination,
                            self.handle_info_response,
                        )
                result = True
            else:
                self.frame += 1
            self.lasttime = nowint
        self.log = result

    def try_log(self):

        if self.diag:
            end = timeit.default_timer()
            r_time = end - self.current_time
            self.r_total += r_time
            self.r_min = min(self.r_min, r_time)
            self.r_max = max(self.r_max, r_time)

            if self.log:
                # Capture virtual reference FIRST to avoid race condition
                virt = self.effect._virtual
                if not virt:
                    return

                r_avg_sec = (self.r_total / self.fps) if self.fps > 0 else 0.0
                r_avg_ms = r_avg_sec * 1000
                r_min_ms = self.r_min * 1000
                r_max_ms = self.r_max * 1000
                cycle_sec = end - self.last
                cycle_ms = cycle_sec * 1000
                sleep_sec = self.current_time - self.last
                sleep_ms = sleep_sec * 1000

                _LOGGER.warning(
                    "%s: %s: FPS %s Render avg:%.3f min:%.3f max:%.3f Cycle: %.3f Sleep: %.3f (ms)",
                    virt.log_name,
                    self.effect.name,
                    self.fps,
                    r_avg_ms,
                    r_min_ms,
                    r_max_ms,
                    cycle_ms,
                    sleep_ms,
                )
                Teleplot.send(f"{virt.id}_avg_ms:{r_avg_ms}")

                events = self.effect._ledfx.events
                if events.may_have_listeners(
                    Event.VIRTUAL_DIAG, {"virtual_id": virt.id}
                ):
                    events.fire_event(
                        VirtualDiagEvent(
                            virt.id,
                            self.fps,
                            r_avg_sec,
                            self.r_min,
                            self.r_max,
                            cycle_sec,
                            sleep_sec,
                            # handle_info_response rewrites phy while this waits.
                            self.phy.snapshot(),
                        )
                    )
                self.r_min = 1.0
                self.r_max = 0.0
                self.r_total = 0.0
            self.last = end
        return self.log

// Why a light is slow, when the numbers that LedFx sends show it.
import type { FrameRate } from '$lib/api/types';

export type Cause = 'effect' | 'others' | 'sleep' | 'wifi' | 'light';

/** "Much less": under three quarters. LedFx counts one frame short each second, and timers drift. */
const MUCH_LESS = 0.75;
/** Of the time between two frames: what its own drawing takes when that is why it is slow. */
const OWN_SHARE = 1 / 2;
/** And how late its frames begin when something else is. At MUCH_LESS it is a third. */
const LATE_SHARE = 1 / 4;
/** docs/troubleshoot/network.md: "The signal should be better than -70 dBm". */
const WEAK_DBM = -70;

export function adviceFor({
	fps,
	targetFps,
	drawMs,
	lateMs,
	devices
}: FrameRate): Cause | undefined {
	if (fps < targetFps * MUCH_LESS) {
		const betweenMs = 1000 / targetFps;
		if (drawMs >= betweenMs * OWN_SHARE) return 'effect';
		if (lateMs >= betweenMs * LATE_SHARE) return 'others';
	}
	// 0 is a device that shows nothing from LedFx, which says nothing about how much it can take.
	const fallBehind = devices.filter(
		({ fps, sentFps }) => fps && sentFps && fps < sentFps * MUCH_LESS
	);
	// Before a weak signal, as it is easy to switch off. A light that keeps up can sleep.
	if (fallBehind.some(({ wifiSleeps }) => wifiSleeps)) return 'sleep';
	if (devices.some(({ rssi }) => rssi !== null && rssi <= WEAK_DBM)) return 'wifi';
	if (fallBehind.length > 0) return 'light';
}

export interface Held {
	shown?: Cause;
	next?: Cause;
	/** Since when it has been `next`. */
	since: number;
}

/** How long a cause has to hold, or to stay away, before the advice changes. */
const HOLD_MS = 5000;
/** LedFx asks a light for its own numbers every ten seconds: one from before a change has to be gone. */
const HOLD_LIGHTS_NUMBERS_MS = 15_000;
const FROM_LIGHT: (Cause | undefined)[] = ['sleep', 'wifi', 'light'];

export function steady({ shown, next, since }: Held, cause: Cause | undefined, now: number): Held {
	if (cause === shown) return { shown, next: cause, since: now };
	if (cause !== next) return { shown, next: cause, since: now };
	const hold = [cause, shown].some((one) => one && FROM_LIGHT.includes(one))
		? HOLD_LIGHTS_NUMBERS_MS
		: HOLD_MS;
	return now - since >= hold ? { shown: cause, next, since: now } : { shown, next, since };
}

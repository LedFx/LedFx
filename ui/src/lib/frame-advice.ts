// Why a light is slow, when the numbers that LedFx sends show it.
import type { FrameRate } from '$lib/api/types';

export type Cause = 'computer' | 'wifi' | 'light';

/** "Much less": under three quarters. LedFx counts one frame short each second, and timers drift. */
const MUCH_LESS = 0.75;
/** docs/troubleshoot/network.md: "If you are -70 or worse, you are going to have a bad time." */
const WEAK_DBM = -70;

export function adviceFor({
	fps,
	targetFps,
	devices
}: Pick<FrameRate, 'fps' | 'targetFps' | 'devices'>): Cause | undefined {
	if (fps < targetFps * MUCH_LESS) return 'computer';
	if (devices.some(({ rssi }) => rssi !== null && rssi <= WEAK_DBM)) return 'wifi';
	// 0 is a device that shows nothing from LedFx, which says nothing about how much it can take.
	if (devices.some(({ fps, sentFps }) => fps && sentFps && fps < sentFps * MUCH_LESS))
		return 'light';
}

export interface Held {
	shown?: Cause;
	next?: Cause;
	/** Since when it has been `next`. */
	since: number;
}

/** How long a cause has to hold, or to stay away, before the advice changes. */
const HOLD_MS = 5000;

export function steady({ shown, next, since }: Held, cause: Cause | undefined, now: number): Held {
	if (cause === shown) return { shown, next: cause, since: now };
	if (cause !== next) return { shown, next: cause, since: now };
	return now - since >= HOLD_MS ? { shown: cause, next, since: now } : { shown, next, since };
}

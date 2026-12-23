// How quickly a setting follows the sound.
import type { Follow } from './look';
import type { Signal } from './signals';

type Times = { riseMs: number; fallMs: number };

type Given = Pick<Follow, 'follow' | 'riseMs' | 'fallMs'>;

/** The rise and fall of a follow, with those of its signal where it gives none. */
export function timesOf({ follow, riseMs, fallMs }: Given, signals: readonly Signal[]): Times {
	const suits = signals.find(({ id }) => id === follow);
	return { riseMs: riseMs ?? suits?.riseMs ?? 0, fallMs: fallMs ?? suits?.fallMs ?? 0 };
}

export const SPEEDS = ['snappy', 'smooth', 'slow'] as const;
export type Speed = (typeof SPEEDS)[number];

/** Snappy is not here: it gives no times, which is what suits the signal. */
const SLOWER: Record<Exclude<Speed, 'snappy'>, Times> = {
	smooth: { riseMs: 100, fallMs: 600 },
	slow: { riseMs: 500, fallMs: 2000 }
};

export function atSpeed(follow: Follow, speed: Speed): Follow {
	const { follow: signal, from, to, value } = follow;
	const bare = { follow: signal, from, to, ...(value !== undefined && { value }) };
	return speed === 'snappy' ? bare : { ...bare, ...SLOWER[speed] };
}

/** undefined: times of its own. */
export function speedOf(follow: Given, signals: readonly Signal[]): Speed | undefined {
	const { riseMs, fallMs } = timesOf(follow, signals);
	return SPEEDS.find((speed) => {
		const times = speed === 'snappy' ? timesOf({ follow: follow.follow }, signals) : SLOWER[speed];
		return times.riseMs === riseMs && times.fallMs === fallMs;
	});
}

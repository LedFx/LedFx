// How far something that plays is, between two answers of LedFx.

export interface Progress {
	/** Where it was when LedFx said so. In milliseconds, as everything here. */
	position: number;
	/** How long it is, where that is known. */
	duration?: number;
	isPlaying: boolean;
	/** When LedFx said so, by `performance.now()`: the clocks of two devices can differ. */
	readAt: number;
}

export function positionAt({ position, duration, isPlaying, readAt }: Progress, now: number) {
	const passed = isPlaying ? Math.max(0, now - readAt) : 0;
	return Math.min(position + passed, duration ?? Infinity);
}

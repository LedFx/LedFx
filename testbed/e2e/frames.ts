import { monotonicMs } from '../wall/lights.ts';

/** A picture as it arrived at the wall. */
export interface Recorded {
	atMs: number;
	/** Three bytes a pixel. */
	rgb: Uint8Array;
}

/** What arrived for a light while somebody looked: also when nothing did. */
export interface Recording {
	frames: Recorded[];
	fromMs: number;
	toMs: number;
}

/** Reads the wall's /frames, a line of JSON for each picture. */
export class FrameReader {
	#frames: Recorded[] = [];
	#fromMs = monotonicMs();
	#hangUp: AbortController;
	#done: Promise<void>;

	static async open(address: string): Promise<FrameReader> {
		const hangUp = new AbortController();
		const { body } = await fetch(address, { signal: hangUp.signal });
		return new FrameReader(body!, hangUp);
	}

	private constructor(body: ReadableStream<Uint8Array>, hangUp: AbortController) {
		this.#hangUp = hangUp;
		this.#done = this.#read(body).catch((error: Error) => {
			if (error.name !== 'AbortError') throw error;
		});
	}

	async #read(body: ReadableStream<Uint8Array>): Promise<void> {
		const text = new TextDecoder();
		let rest = '';
		for await (const bytes of body) {
			const lines = (rest + text.decode(bytes, { stream: true })).split('\n');
			rest = lines.pop()!;
			for (const line of lines) {
				const { atMs, rgb } = JSON.parse(line);
				this.#frames.push({ atMs, rgb: Buffer.from(rgb, 'base64') });
			}
		}
	}

	async stop(): Promise<Recording> {
		const toMs = monotonicMs();
		this.#hangUp.abort();
		await this.#done;
		return { frames: this.#frames, fromMs: this.#fromMs, toMs };
	}
}

/** Pictures a second, over all of the time. */
export const rateOf = ({ frames, fromMs, toMs }: Recording): number =>
	(frames.length * 1000) / (toMs - fromMs);

/** The longest time without a picture, in milliseconds, also before the first and after the last. */
export function longestGap({ frames, fromMs, toMs }: Recording): number {
	const times = [fromMs, ...frames.map(({ atMs }) => atMs), toMs];
	return Math.max(...times.slice(1).map((atMs, i) => atMs - times[i]!));
}

const STEP_MS = 10;

/**
 * How often the lights get bright, in milliseconds: the shift, between "from" and "to", with which their
 * brightness looks most like itself.
 */
export function pulseOf({ frames }: Recording, from: number, to: number): number {
	const levels = everyStep(frames);
	const mean = levels.reduce((sum, level) => sum + level, 0) / levels.length;
	const around = levels.map((level) => level - mean);
	const alike = (shift: number) => {
		let sum = 0;
		for (let i = shift; i < around.length; i++) sum += around[i]! * around[i - shift]!;
		return sum / (around.length - shift);
	};
	let best = from / STEP_MS;
	for (let shift = best; shift <= to / STEP_MS; shift++)
		if (alike(shift) > alike(best)) best = shift;
	return best * STEP_MS;
}

/** The brightness at each step of time: pictures don't come evenly. */
function everyStep(frames: Recorded[]): number[] {
	const levels: number[] = [];
	const start = frames[0]!.atMs;
	for (const { atMs, rgb } of frames) {
		const level = rgb.reduce((sum, value) => sum + value, 0);
		const step = Math.floor((atMs - start) / STEP_MS);
		while (levels.length < step) levels.push(levels.at(-1) ?? level);
		levels[step] = level;
	}
	return levels;
}

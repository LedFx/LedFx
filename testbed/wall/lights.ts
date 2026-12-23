/** What a light shows now, and how it got there. */
export interface Light {
	name: string;
	pixels: number;
	/** Whole pictures. */
	frames: number;
	/** Packets that don't keep to the protocol. */
	malformed: number;
	/** Since the last packet. */
	ageMs: number;
	/** When the first packet came, on the clock of monotonicMs. */
	firstAtMs: number;
}

/** A whole picture, as a recording has it. */
export interface Frame {
	light: string;
	/** When it was whole, on the clock of monotonicMs. */
	atMs: number;
	/** Three bytes a pixel. */
	rgb: Uint8Array;
}

interface Stored {
	rgb: Uint8Array;
	frames: number;
	malformed: number;
	firstAt: number;
	at: number;
}

/**
 * The clock that every program on this machine shares, in a container or not: Python's
 * time.monotonic() reads the same one. So what is sent and what arrives can be compared.
 */
export const monotonicMs = () => Number(process.hrtime.bigint()) / 1e6;

/** More than anyone has. A number that says so is wrong. */
const MOST_CHANNELS = 3_000_000;

const hex = (value: number) => value.toString(16).padStart(2, '0');

/** Every light on the wall. There is one for each protocol, or for each device of a brand. */
export class Lights {
	#lights = new Map<string, Stored>();
	#watchers = new Set<(frame: Frame) => void>();
	#now: () => number;

	constructor(now: () => number = monotonicMs) {
		this.#now = now;
	}

	#light(name: string): Stored {
		let light = this.#lights.get(name);
		if (!light) {
			light = { rgb: new Uint8Array(), frames: 0, malformed: 0, firstAt: this.#now(), at: 0 };
			this.#lights.set(name, light);
		}
		light.at = this.#now();
		return light;
	}

	/** Some of its pixels, from the one at "first", counted from 0. */
	show(name: string, first: number, rgb: Uint8Array): void {
		this.showChannels(name, first * 3, rgb);
	}

	/** Some of its reds, greens and blues, from the one at "first", counted from 0. */
	showChannels(name: string, first: number, values: Uint8Array): void {
		if (!(first + values.length <= MOST_CHANNELS)) return this.malformed(name);
		const light = this.#light(name);
		const end = Math.ceil((first + values.length) / 3) * 3;
		if (end > light.rgb.length) {
			const larger = new Uint8Array(end);
			larger.set(light.rgb);
			light.rgb = larger;
		}
		light.rgb.set(values, first);
	}

	/** The picture is whole. */
	done(name: string): void {
		const light = this.#light(name);
		light.frames++;
		for (const tell of this.#watchers) tell({ light: name, atMs: light.at, rgb: light.rgb });
	}

	/** Tells of every whole picture from now on, until the function it gives is called. */
	watch(tell: (frame: Frame) => void): () => void {
		this.#watchers.add(tell);
		return () => void this.#watchers.delete(tell);
	}

	malformed(name: string): void {
		this.#light(name).malformed++;
	}

	list(): Light[] {
		return [...this.#lights].map(([name, { rgb, frames, malformed, firstAt, at }]) => ({
			name,
			pixels: rgb.length / 3,
			frames,
			malformed,
			ageMs: this.#now() - at,
			firstAtMs: firstAt
		}));
	}

	/** Its colours as #rrggbb. Undefined: nothing came for it. */
	colours(name: string): string[] | undefined {
		const rgb = this.#lights.get(name)?.rgb;
		if (!rgb) return undefined;
		return Array.from(
			{ length: rgb.length / 3 },
			(_, i) => `#${hex(rgb[i * 3]!)}${hex(rgb[i * 3 + 1]!)}${hex(rgb[i * 3 + 2]!)}`
		);
	}

	/** As if nothing had come for it. */
	forget(name: string): void {
		this.#lights.delete(name);
	}

	clear(): void {
		this.#lights.clear();
	}
}

/** Red, green and blue of pixels that have a white too. */
export function withoutWhite(rgbw: Uint8Array): Uint8Array {
	const rgb = new Uint8Array((rgbw.length / 4) * 3);
	for (let from = 0, to = 0; from < rgbw.length; from += 4, to += 3) {
		rgb.set(rgbw.subarray(from, from + 3), to);
	}
	return rgb;
}

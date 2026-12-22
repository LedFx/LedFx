import type { VirtualId } from '$lib/api/types';
import type { Frame } from './frame';

type Watcher = (frame: Frame) => void;

/** What somebody can show. LedFx makes a larger light smaller, and sends no more than this. */
export interface Wanted {
	maxPixels: number;
	/** At most: a light that is drawn less often sends fewer. */
	fps: number;
}

interface Source {
	onFrame(id: VirtualId, wanted: Wanted, listener: Watcher): () => void;
}

interface Stream {
	watchers: Set<Watcher>;
	/** Not shown yet. */
	newest?: Frame;
	last?: Frame;
	stop?: () => void;
}

/**
 * Live pictures of the lights. Everyone who watches a light at the same size and rate shares them.
 *
 * Frames can come faster than the screen draws. Only the newest is shown, just before the screen
 * draws, and all lights together.
 */
export class Previews {
	#source: Source;
	#streams = new Map<string, Stream>();
	#isDue = false;

	constructor(source: Source) {
		this.#source = source;
	}

	watch(id: VirtualId, wanted: Wanted, watcher: Watcher): () => void {
		const key = JSON.stringify([id, wanted.maxPixels, wanted.fps]);
		const stream = this.#streams.get(key) ?? this.#start(key, id, wanted);
		stream.watchers.add(watcher);
		if (stream.last) watcher(stream.last);
		return () => {
			stream.watchers.delete(watcher);
			if (stream.watchers.size > 0 || this.#streams.get(key) !== stream) return;
			stream.stop?.();
			this.#streams.delete(key);
		};
	}

	#start(key: string, id: VirtualId, wanted: Wanted): Stream {
		const stream: Stream = { watchers: new Set() };
		stream.stop = this.#source.onFrame(id, wanted, (frame) => {
			stream.newest = frame;
			if (this.#isDue) return;
			this.#isDue = true;
			requestAnimationFrame(() => this.#draw());
		});
		this.#streams.set(key, stream);
		return stream;
	}

	#draw(): void {
		this.#isDue = false;
		for (const stream of this.#streams.values()) {
			const { newest } = stream;
			if (!newest) continue;
			stream.newest = undefined;
			stream.last = newest;
			for (const watcher of stream.watchers) watcher(newest);
		}
	}
}

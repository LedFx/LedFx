import { attempt } from './attempt';

/** Two presses within this time are a double click. */
const DOUBLE_CLICK_MS = 500;

/** What a press on a card or a tile started, until LedFx has done it. */
export class Starting {
	busy = $state(false);
	#pressed = -Infinity;

	/** A double click counts once: the second press would pause what the first one played. */
	async run(failure: string, start: () => Promise<void>): Promise<void> {
		const now = performance.now();
		if (this.busy || now - this.#pressed < DOUBLE_CLICK_MS) return;
		this.#pressed = now;
		this.busy = true;
		await attempt(failure, start);
		this.busy = false;
	}
}

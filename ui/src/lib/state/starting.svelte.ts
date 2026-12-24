import { attempt } from './attempt';

/** Two presses within this time are a double click. */
const DOUBLE_CLICK_MS = 500;

/** The last press of all: with another one between them, two are no double click. */
let last: { of: Starting; at: number } | undefined;

/** What a press on a card or a tile started, until LedFx has done it. */
export class Starting {
	busy = $state(false);

	/** A double click counts once: the second press would pause what the first one played. */
	async run(failure: string, start: () => Promise<void>): Promise<void> {
		const at = performance.now();
		if (this.busy || (last?.of === this && at - last.at < DOUBLE_CLICK_MS)) return;
		last = { of: this, at };
		this.busy = true;
		const isStarted = await attempt(failure, start);
		if (!isStarted && last?.of === this) last = undefined; // to try again at once
		this.busy = false;
	}
}

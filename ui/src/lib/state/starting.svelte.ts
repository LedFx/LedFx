import { attempt } from './attempt';

/** What a press on a card or a tile started, until LedFx has done it. */
export class Starting {
	busy = $state(false);

	async run(failure: string, start: () => Promise<void>): Promise<void> {
		this.busy = true;
		await attempt(failure, start);
		this.busy = false;
	}
}

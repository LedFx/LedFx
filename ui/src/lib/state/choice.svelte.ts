import { attempt } from './attempt';
import { latest } from './latest';

/** One of a list, which counts at once. However fast somebody goes through it, the last one stays. */
export class Choice<T> {
	/** What was chosen, until LedFx has it or refused it. */
	wanted = $state.raw<T>();
	readonly #save: () => Promise<void>;

	constructor(failure: (one: T) => string, save: (one: T) => Promise<unknown>) {
		this.#save = latest(async () => {
			const one = this.wanted;
			if (one === undefined) return;
			await attempt(failure(one), () => save(one));
			if (this.wanted === one) this.wanted = undefined;
		});
	}

	choose(one: T) {
		this.wanted = one;
		void this.#save();
	}
}

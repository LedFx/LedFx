import { m } from '$lib/paraglide/messages.js';
import { createSubscriber } from 'svelte/reactivity';
import { api } from '$lib/api/client';
import type { Preset } from '$lib/api/types';
import { attempt } from './attempt';

type OnChanged = (type: string, listener: () => void) => () => void;

/**
 * The presets of one type of effect. They are read once something shows them, and again when LedFx
 * says that they changed, for as long as anything shows them.
 */
export class Presets {
	#list = $state.raw<Preset[]>([]);
	#subscribe: () => void;
	#isShown = false;
	readonly type: string;

	constructor(type: string, onChanged: OnChanged) {
		this.type = type;
		this.#subscribe = createSubscriber(() => {
			this.#isShown = true;
			void this.read();
			const stop = onChanged(type, () => void this.read());
			return () => {
				this.#isShown = false;
				stop();
			};
		});
	}

	get list(): Preset[] {
		this.#subscribe();
		return this.#list;
	}

	/** After a reconnect. Those that nothing shows are read when something does. */
	readAgain(): void {
		if (this.#isShown) void this.read();
	}

	/** After a change made here: LedFx's notice can come later. */
	read = (): Promise<boolean> =>
		attempt(m.presets_unreadable(), async () => {
			this.#list = await api.presets(this.type);
		});
}

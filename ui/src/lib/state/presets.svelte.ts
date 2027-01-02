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
	#isRead = $state(false);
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

	/** LedFx has told them, or couldn't: what shows them has all there is to show. */
	get isRead(): boolean {
		this.#subscribe();
		return this.#isRead;
	}

	/** Reads them before something shows them. */
	async prepare(): Promise<void> {
		if (!this.#isRead) await this.read();
	}

	/** After a reconnect. Those that nothing shows are read when something does. */
	readAgain(): void {
		if (this.#isShown) void this.read();
	}

	/** After a change made here: LedFx's notice can come later. */
	read = async (): Promise<boolean> => {
		const isDone = await attempt(m.presets_unreadable(), async () => {
			this.#list = await api.presets(this.type);
		});
		this.#isRead = true;
		return isDone;
	};
}

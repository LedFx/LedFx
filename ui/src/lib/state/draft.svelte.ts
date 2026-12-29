import { SvelteSet } from 'svelte/reactivity';
import { ApiError, messageOf } from '$lib/api/errors';
import type { Settings } from '$lib/api/types';
import { connection } from './connection.svelte';
import { watchUnsaved } from './unsaved';

/** Between two requests, so that dragging a slider doesn't flood LedFx. */
export const PAUSE_MS = 50;

type Refused = (key: string, value: unknown, reason: string) => void;

/**
 * Edits of some settings that are on their way to LedFx.
 *
 * An edit shows at once. One request runs at a time, and what changes meanwhile goes into the next.
 * When LedFx has a value, or refuses it, the draft of it ends and the stored value shows again.
 */
export class Draft {
	#send: (changes: Settings) => Promise<unknown>;
	#values = $state<Settings>({});
	#errors = $state<Record<string, string>>({});
	/** Of those that LedFx didn't answer: which connection that was. */
	#unanswered = $state<Record<string, number>>({});
	#unsent: Settings = {};
	#sending?: Promise<void>;
	#onRefused?: Refused;

	/**
	 * @param send sends the changes; resolves when the stored settings have them.
	 * @param onRefused for a setting that has no place to show its reason beside it, such as a switch.
	 */
	constructor(send: (changes: Settings) => Promise<unknown>, onRefused?: Refused) {
		this.#send = send;
		this.#onRefused = onRefused;
	}

	/** The settings to show: the stored ones with the edits on top. */
	over(stored: Settings): Settings {
		return { ...stored, ...this.#values };
	}

	/** Why LedFx refused a setting, by its key. That it didn't answer goes once it is back. */
	get errors(): Readonly<Record<string, string>> {
		return this.#errorsThat((key) => !this.#isOver(key));
	}

	/** What `errors` said until LedFx was back. It keeps its room: somebody may be about to press. */
	get past(): Readonly<Record<string, string>> {
		return this.#errorsThat((key) => this.#isOver(key));
	}

	#isOver(key: string): boolean {
		return (this.#unanswered[key] ?? connection.times) !== connection.times;
	}

	#errorsThat(are: (key: string) => boolean): Record<string, string> {
		return Object.fromEntries(Object.entries(this.#errors).filter(([key]) => are(key)));
	}

	/** Forgets what was refused: something else has set all settings. */
	clearErrors(): void {
		this.#errors = {};
	}

	/** Resolves when LedFx has it, or has refused it: `errors` says so. */
	set(key: string, value: unknown): Promise<void> {
		this.#values[key] = value;
		delete this.#errors[key];
		delete this.#unanswered[key];
		this.#unsent[key] = value;
		return (this.#sending ??= this.#pump());
	}

	/** Resolves when every edit so far has reached LedFx, or was refused. */
	settled(): Promise<void> {
		return this.#sending ?? Promise.resolve();
	}

	async #pump(): Promise<void> {
		// Nobody is asked about it when leaving, as it needs only a moment. A reload waits for it.
		const end = watchUnsaved(
			() => false,
			() => this.#sending
		);
		while (Object.keys(this.#unsent).length > 0) {
			const batch = this.#unsent;
			this.#unsent = {};
			try {
				await this.#send(batch);
				this.#settle(Object.keys(batch));
			} catch (error) {
				this.#refused(batch, error);
			}
			await new Promise((done) => setTimeout(done, PAUSE_MS));
		}
		this.#sending = undefined;
		end();
	}

	/** Ends the drafts of these keys, except those edited again since. */
	#settle(keys: Iterable<string>): void {
		for (const key of keys) if (!(key in this.#unsent)) delete this.#values[key];
	}

	#refused(batch: Settings, error: unknown): void {
		const reasons = error instanceof ApiError ? error.fields : {};
		const named = new SvelteSet(Object.keys(batch).filter((key) => key in reasons));
		// LedFx takes all of a request or nothing. If it named the culprits, the others can go again.
		const refused = named.size > 0 ? named : new SvelteSet(Object.keys(batch));
		for (const [key, value] of Object.entries(batch)) {
			if (key in this.#unsent) continue;
			if (refused.has(key)) {
				this.#errors[key] = reasons[key] ?? messageOf(error);
				// The connection there is now: also when LedFx is back already, somebody has to read it.
				if (error instanceof ApiError && error.status === 0)
					this.#unanswered[key] = connection.times;
				this.#onRefused?.(key, value, this.#errors[key]);
			} else this.#unsent[key] = value;
		}
		this.#settle(refused);
	}
}

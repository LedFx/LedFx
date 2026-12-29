import { untrack } from 'svelte';
import { ApiError, messageOf, reasonsOf } from '$lib/api/errors';
import { connection } from './connection.svelte';

/** Something the user submits: whether it is on its way, and why LedFx refused it. */
export class Submission {
	busy = $state(false);
	/** The reasons by setting. */
	fields = $state.raw<Readonly<Record<string, string>>>({});

	#problem = $state<string>();
	/** When LedFx didn't answer: which connection that was. */
	#unanswered = $state<number>();
	/** Another number once a dialog has opened again. */
	#opening = 0;

	/** Why LedFx refused it. That it didn't answer goes once it is back. */
	get problem(): string | undefined {
		return this.#isOver ? undefined : this.#problem;
	}
	set problem(reason: string | undefined) {
		this.#problem = reason;
		this.#unanswered = undefined;
	}

	/** What `problem` said until LedFx was back. It keeps its room: somebody may be about to press. */
	get over(): string | undefined {
		return this.#isOver ? this.#problem : undefined;
	}

	/** Whether the last try failed, also once LedFx is back. */
	get failed(): boolean {
		return this.#problem !== undefined;
	}

	get #isOver(): boolean {
		return this.#unanswered !== undefined && this.#unanswered !== connection.times;
	}

	/** The last refusal shows until there is a new answer: nothing moves while a button is pressed. */
	async run(action: () => Promise<unknown>): Promise<boolean> {
		const opening = this.#opening;
		const counts = () => opening === this.#opening;
		// LedFx can be back before this has failed. An effect that submits doesn't run again for it.
		const times = untrack(() => connection.times);
		this.busy = true;
		try {
			await action();
			if (counts()) this.clear();
			return counts();
		} catch (error) {
			if (!counts()) return false;
			this.problem = messageOf(error);
			if (error instanceof ApiError && error.status === 0) this.#unanswered = times;
			this.fields = error instanceof ApiError ? error.fields : {};
			return false;
		} finally {
			if (counts()) this.busy = false;
		}
	}

	/** For a dialog that opens again: an answer to what was sent before is not about it. */
	startOver(): void {
		this.#opening++;
		this.busy = false;
		this.clear();
	}

	/** The reasons that stand beside no setting: `isShown` says which have a place. */
	unplaced(isShown: (key: string) => boolean): string | undefined {
		const reasons = Object.entries(this.fields);
		if (!reasons.some(([key]) => isShown(key))) return this.problem;
		return reasonsOf(reasons.filter(([key]) => !isShown(key)).map(([, reason]) => reason));
	}

	/** Their reasons no longer hold: the settings have another value, or aren't needed any more. */
	forget(...keys: string[]): void {
		if (!keys.some((key) => key in this.fields)) return;
		const kept = Object.entries(this.fields).filter(([key]) => !keys.includes(key));
		this.fields = Object.fromEntries(kept);
		this.problem = reasonsOf(kept.map(([, reason]) => reason));
	}

	clear(): void {
		this.problem = undefined;
		this.fields = {};
	}
}

import { ApiError, messageOf, reasonsOf } from '$lib/api/errors';

/** Something the user submits: whether it is on its way, and why LedFx refused it. */
export class Submission {
	busy = $state(false);
	problem = $state<string>();
	/** The reasons by setting. */
	fields = $state.raw<Readonly<Record<string, string>>>({});

	/** Another number once a dialog has opened again. */
	#opening = 0;

	/** The last refusal shows until there is a new answer: nothing moves while a button is pressed. */
	async run(action: () => Promise<unknown>): Promise<boolean> {
		const opening = this.#opening;
		const counts = () => opening === this.#opening;
		this.busy = true;
		try {
			await action();
			if (counts()) this.clear();
			return counts();
		} catch (error) {
			if (!counts()) return false;
			this.problem = messageOf(error);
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

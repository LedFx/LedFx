import { ApiError, messageOf, reasonsOf } from '$lib/api/errors';

/** Something the user submits: whether it is on its way, and why LedFx refused it. */
export class Submission {
	busy = $state(false);
	problem = $state<string>();
	/** The reasons by setting. */
	fields = $state.raw<Readonly<Record<string, string>>>({});

	/** The last refusal shows until there is a new answer: nothing moves while a button is pressed. */
	async run(action: () => Promise<unknown>): Promise<boolean> {
		this.busy = true;
		try {
			await action();
			this.clear();
			return true;
		} catch (error) {
			this.problem = messageOf(error);
			this.fields = error instanceof ApiError ? error.fields : {};
			return false;
		} finally {
			this.busy = false;
		}
	}

	/** The reasons that stand beside no setting: `isShown` says which have a place. */
	unplaced(isShown: (key: string) => boolean): string | undefined {
		const reasons = Object.entries(this.fields);
		if (!reasons.some(([key]) => isShown(key))) return this.problem;
		return reasonsOf(reasons.filter(([key]) => !isShown(key)).map(([, reason]) => reason));
	}

	clear(): void {
		this.problem = undefined;
		this.fields = {};
	}
}

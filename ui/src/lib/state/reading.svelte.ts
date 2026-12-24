import { messageOf } from '$lib/api/errors';
import { latest } from './latest';

/** What only one part of a page reads of LedFx: why that failed, and reading again after a change. */
export class Reading {
	problem = $state<string>();
	readonly read: () => Promise<void>;

	constructor(fetch: () => Promise<void>) {
		this.read = latest(async () => {
			try {
				await fetch();
				this.problem = undefined;
			} catch (error) {
				this.problem = messageOf(error);
			}
		});
	}

	/** Resolves when what the action did has been read. */
	readonly change = async (action: Promise<unknown>) => {
		await action;
		await this.read();
	};
}

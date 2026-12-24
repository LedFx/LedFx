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

	/**
	 * For what LedFx doesn't tell about: reads it now, and every few seconds while the page is in
	 * sight. Returns how to stop, for an `$effect`.
	 */
	readonly follow = () => {
		void this.read();
		const timer = setInterval(() => {
			if (!document.hidden) void this.read();
		}, 3000);
		return () => clearInterval(timer);
	};

	/** Resolves when what the action did has been read. */
	readonly change = async (action: Promise<unknown>) => {
		await action;
		await this.read();
	};
}

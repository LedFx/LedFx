import type { api } from '$lib/api/client';
import { ApiError, isGone, messageOf } from '$lib/api/errors';
import type { InstallStep } from '$lib/api/types';

type Calls = Pick<typeof api, 'startInstall' | 'followInstall' | 'cancelJob'>;

/** The update that LedFx installs itself, whoever pressed for it, and on whatever page. */
export class Install {
	/** What LedFx does for it now. */
	step = $state.raw<InstallStep>();
	canCancel = $state(false);
	/** The new version is ready, and LedFx ends to start it. */
	isHandedOver = $state(false);
	/** Why it didn't go. */
	problem = $state<string>();
	#calls: Calls;
	#job?: string;
	/** How often LedFx answered again: what an answer from before says no longer holds. */
	#returns = 0;

	constructor(calls: Calls) {
		this.#calls = calls;
	}

	get isUnderWay(): boolean {
		return !!this.step || this.isHandedOver;
	}

	/** While LedFx installs it, that it can't be reached is part of it. Before that it is a fault. */
	get mayBeAway(): boolean {
		return this.isHandedOver || this.step?.doing === 'installing';
	}

	async start(): Promise<void> {
		if (this.isUnderWay) return;
		this.#begin();
		// Before the answer comes, this one can end and another page begin the next, which counts then.
		try {
			const job = await this.#calls.startInstall();
			if (!this.#job) await this.follow(job);
		} catch (error) {
			if (this.#job) return;
			this.step = undefined;
			this.problem = messageOf(error);
		}
	}

	#begin(): void {
		this.problem = undefined;
		this.step = { doing: 'downloading' };
		this.canCancel = false;
	}

	/** Resolves when nothing more is heard of this job. */
	async follow(job: string): Promise<void> {
		if (job === this.#job) return;
		// What the last one did, and its Cancel, aren't for this one.
		if (this.#job) this.#begin();
		this.#job = job;
		this.problem = undefined;
		/** Another page can cancel this one and begin the next, before this one hears of it. */
		const isCurrent = () => job === this.#job;
		let returns = this.#returns;
		try {
			await this.#calls.followInstall(job, (step, canCancel) => {
				if (!isCurrent()) return;
				returns = this.#returns;
				this.step = step;
				this.canCancel = canCancel;
			});
			if (isCurrent()) this.isHandedOver = returns === this.#returns;
		} catch (error) {
			// Somebody cancelled it, which is no fault. Or the new LedFx is there already, and says
			// itself what came of it.
			const isFault = error instanceof ApiError && !isGone(error);
			if (isFault && isCurrent()) this.problem = messageOf(error);
		} finally {
			if (isCurrent()) {
				this.step = undefined;
				this.canCancel = false;
				this.#job = undefined; // whoever presses again can get the same one
			}
		}
	}

	async cancel(): Promise<void> {
		if (this.#job) await this.#calls.cancelJob(this.#job);
	}

	/** LedFx answers again: the new one, or the old one when it didn't go. */
	isBack(): void {
		this.#returns++;
		this.isHandedOver = false;
	}
}

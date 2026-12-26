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

	constructor(calls: Calls) {
		this.#calls = calls;
	}

	get isUnderWay(): boolean {
		return !!this.step || this.isHandedOver;
	}

	async start(): Promise<void> {
		if (this.isUnderWay) return;
		this.problem = undefined;
		this.step = { doing: 'downloading' };
		try {
			await this.follow(await this.#calls.startInstall());
		} catch (error) {
			this.step = undefined;
			this.problem = messageOf(error);
		}
	}

	/** Resolves when nothing more is heard of this job. */
	async follow(job: string): Promise<void> {
		if (job === this.#job) return;
		this.#job = job;
		this.problem = undefined;
		try {
			await this.#calls.followInstall(job, (step, canCancel) => {
				this.step = step;
				this.canCancel = canCancel;
			});
			this.isHandedOver = true;
		} catch (error) {
			// Somebody cancelled it, which is no fault. Or the new LedFx is there already, and says
			// itself what came of it.
			if (error instanceof ApiError && !isGone(error)) this.problem = messageOf(error);
		} finally {
			this.step = undefined;
			this.canCancel = false;
		}
	}

	async cancel(): Promise<void> {
		if (this.#job) await this.#calls.cancelJob(this.#job);
	}

	/** LedFx answers again: the new one, or the old one when it didn't go. */
	isBack(): void {
		this.isHandedOver = false;
	}
}

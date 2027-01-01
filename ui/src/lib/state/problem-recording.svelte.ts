import type { api } from '$lib/api/client';
import type { ProblemRecording, SupportPackage } from '$lib/api/types';
import { download } from '$lib/download';
import type { Progress } from '$lib/progress';
import { connection } from './connection.svelte';

type Calls = Pick<
	typeof api,
	'startRecording' | 'stopRecording' | 'removeRecording' | 'supportPackage'
>;

interface Made extends SupportPackage {
	/** What it was made of, see `#current`. */
	of: string;
	hasRecording: boolean;
	isSaved: boolean;
}

/** What LedFx records for a report file, whoever started it, and the file with it. */
export class RecordedProblem {
	/** As LedFx has it. */
	now = $state.raw<ProblemRecording>();
	/** How long it is. */
	time = $state.raw<Progress>({ position: 0, isPlaying: false, readAt: 0 });
	/** The file is being put together, for somebody who pressed for it. */
	isSaving = $state(false);
	/** LedFx was restarted before anybody saved it. */
	isLost = $state(false);
	#made = $state.raw<Made>();
	#connection = 0;
	#calls: Calls;

	constructor(calls: Calls) {
		this.#calls = calls;
	}

	/** Which recording there is, and whether it still runs. */
	get #current(): string {
		return `${this.now?.state} ${this.now?.started_at}`;
	}

	/** The file as it is now, once this page has asked for it. */
	get made(): Made | undefined {
		return this.#made?.of === this.#current ? this.#made : undefined;
	}

	get isRunning(): boolean {
		return this.now?.state === 'running';
	}

	isRead(recording: ProblemRecording): void {
		const wasThere = this.now && this.now.state !== 'none' && !this.made?.isSaved;
		const wasAway = connection.times !== this.#connection;
		this.#connection = connection.times;
		if (recording.state !== 'none') this.isLost = false;
		// Else somebody threw it away.
		else if (wasThere && wasAway) this.isLost = true;
		this.now = recording;
		this.time = {
			position: recording.duration_s * 1000,
			isPlaying: recording.state === 'running',
			readAt: performance.now()
		};
	}

	/** The page opens: without a recording, its file is of now and not of the last visit. */
	opens(): void {
		if (!this.#made?.of.startsWith('stopped')) this.#made = undefined;
	}

	async start(): Promise<void> {
		await this.#calls.startRecording();
	}

	async cancel(): Promise<void> {
		await this.#calls.removeRecording();
	}

	/** For whoever looks: first what is there at once, then also how fast the lights are now. */
	async look(signal: AbortSignal): Promise<void> {
		if (!this.made) await this.#make(false, signal);
		if (this.made && !this.made.hasRecording) await this.#make(true, signal);
	}

	/** Stops the recording if it still runs, and saves the file with it. */
	async stopAndSave(): Promise<void> {
		this.isSaving = true;
		try {
			if (this.isRunning) await this.#calls.stopRecording();
			this.save(this.made ?? (await this.#make(false)));
		} finally {
			this.isSaving = false;
		}
	}

	save(made: Made): void {
		const { file_name, zip_base64 } = made;
		const bytes = Uint8Array.from(atob(zip_base64), (each) => each.charCodeAt(0));
		download(file_name, new Blob([bytes], { type: 'application/zip' }));
		if (made.of === this.#current) this.#made = { ...made, isSaved: true };
	}

	async #make(record: boolean, signal?: AbortSignal): Promise<Made> {
		const of = this.#current;
		const hasRecording = record || this.now?.state !== 'none';
		const answer = await this.#calls.supportPackage(record, signal);
		// Somebody can have saved it while the page still asked for it.
		const made = { ...answer, of, hasRecording, isSaved: this.made?.isSaved ?? false };
		// One that was asked for before something changed doesn't take the newer one's place.
		if (of === this.#current) this.#made = made;
		return made;
	}
}

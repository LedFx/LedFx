import { ApiError, messageOf } from '$lib/api/errors';
import type { VirtualId } from '$lib/api/types';
import type { EffectDraft } from '$lib/api/v2/effect-drafts';
import { m } from '$lib/paraglide/messages.js';
import { latest } from '$lib/state/latest';
import type { LedFx } from '$lib/state/ledfx.svelte';
import { errorsOf, type Definition, type Reason } from './wire';

/** Between two changes, so that dragging a slider doesn't flood LedFx. */
const PAUSE_MS = 50;
/** LedFx ends a draft that nobody renews. */
const RENEW_MS = 50_000;

const isGone = (error: unknown) => error instanceof ApiError && error.status === 404;

/** Keeps LedFx's draft of an effect as it is on the screen, for as long as the page is open. */
export class DraftSession {
	/** How LedFx draws it. Undefined before its first answer, and once it has ended. */
	draft = $state.raw<EffectDraft>();
	/** Why LedFx refused the last change. */
	reasons = $state.raw<readonly Reason[]>([]);
	/** LedFx ended it, as after the browser slept or LedFx started again. */
	hasEnded = $state(false);

	#ledfx: Pick<LedFx, 'api' | 'onDraftChanged'>;
	#effect: string;
	#light: VirtualId | null;
	#wanted!: Definition;
	#isClosed = false;
	#isStarting = false;
	#startedOn: VirtualId | null = null;
	#stopHearing?: () => void;
	#timer: ReturnType<typeof setInterval>;

	/**
	 * effect: the saved one that it is to change. light: null for none, until show(). The draft begins
	 * with the first change.
	 */
	constructor(
		ledfx: Pick<LedFx, 'api' | 'onDraftChanged'>,
		effect: string,
		light: VirtualId | null
	) {
		this.#ledfx = ledfx;
		this.#effect = effect;
		this.#light = light;
		this.#timer = setInterval(() => void this.#renew(), RENEW_MS);
	}

	/** What to show once somebody asks for it. LedFx isn't told. */
	prepare(definition: Definition): void {
		this.#wanted = definition;
	}

	/** Shows it as it is now. */
	change(definition: Definition): void {
		this.#wanted = definition;
		if (!this.hasEnded) void this.#sync();
	}

	/** Puts it on a light, or takes it off with null. Rejects when the light can't show it. */
	async show(light: VirtualId | null): Promise<void> {
		if (light) this.#light = light;
		if (this.draft) {
			try {
				this.#take(await this.#ledfx.api.moveDraft(this.draft.id, light));
				return;
			} catch (error) {
				if (!isGone(error)) throw error;
				this.#end();
			}
		}
		if (!light) return;
		this.hasEnded = false;
		await this.#sync();
		const { draft } = this;
		if (!draft) throw new Error(this.reasons[0]?.message);
		// It was being started already, for another light or for none.
		if (this.#startedOn !== light) this.#take(await this.#ledfx.api.moveDraft(draft.id, light));
	}

	/** In place of the effect, or as a new one under a name. Gives the light that runs it now. */
	async save(name?: string): Promise<VirtualId | null> {
		// LedFx can end the draft at any moment. The second time it goes on no light, and is saved.
		const saved = (await this.#saved(name)) ?? (await this.#saved(name));
		if (!saved) throw new Error(m.effect_editor_interrupted());
		this.draft = undefined;
		this.#stop();
		return saved.light;
	}

	/** undefined: the draft ended before it was saved. */
	async #saved(name?: string): Promise<{ light: VirtualId | null } | undefined> {
		if (this.hasEnded) {
			this.#light = null;
			this.hasEnded = false;
		}
		await this.#sync();
		const [reason] = this.reasons;
		if (reason) throw new Error(reason.message);
		const { draft } = this;
		if (!draft) return undefined;
		const { api } = this.#ledfx;
		// Saving ends it, which is no news.
		this.#stopHearing?.();
		try {
			await api.saveDraft(draft.id, name === undefined ? { effect: this.#effect } : { name });
			return { light: draft.light };
		} catch (error) {
			this.#hear(draft.id);
			await this.#read((id) => api.draft(id));
			if (this.draft) throw error;
			return undefined;
		}
	}

	/** The light goes back to its own effect. */
	end(): void {
		const id = this.draft?.id;
		if (!id) {
			if (this.#isStarting) this.hasEnded = true; // and LedFx is told when it answers
			return;
		}
		this.#end();
		void this.#ledfx.api.endDraft(id).catch(() => undefined);
	}

	/** For good. */
	close(): void {
		this.end();
		this.#stop();
	}

	/** One request at a time. What changes meanwhile goes into the next. */
	#sync = latest(async () => {
		if (this.#isClosed || this.hasEnded) return;
		const sent = this.#wanted;
		const { draft } = this;
		const hasGone = () => !!draft && this.draft?.id !== draft.id;
		try {
			const answer = await (draft
				? this.#ledfx.api.changeDraft(draft.id, sent)
				: this.#start(sent));
			if (hasGone()) return;
			this.#take(answer);
			this.reasons = [];
		} catch (error) {
			if (hasGone()) return;
			if (draft && isGone(error)) this.#end();
			else this.reasons = reasonsOf(error, sent);
		}
		await new Promise((done) => setTimeout(done, PAUSE_MS));
	});

	async #start(definition: Definition): Promise<EffectDraft> {
		const { api } = this.#ledfx;
		const light = this.#light;
		this.#isStarting = true;
		this.#startedOn = light;
		try {
			return await api.startDraft(definition, this.#effect, light).catch((error) => {
				if (!isGone(error)) throw error;
				// Somebody removed the saved effect. The work on it can still become a new one.
				return api.startDraft(definition, null, light);
			});
		} finally {
			this.#isStarting = false;
		}
	}

	#renew = () => this.#read((id) => this.#ledfx.api.changeDraft(id));
	#refresh = latest(() => this.#read((id) => this.#ledfx.api.draft(id)));

	async #read(ask: (id: string) => Promise<EffectDraft>): Promise<void> {
		const id = this.draft?.id;
		if (!id || this.#isClosed) return;
		try {
			const answer = await ask(id);
			if (this.draft?.id === id) this.#take(answer);
		} catch (error) {
			// Without an answer nothing is known: the next one tells.
			if (isGone(error) && this.draft?.id === id) this.#end();
		}
	}

	#take(draft: EffectDraft): void {
		if (this.#isClosed || this.hasEnded) {
			// The page went while LedFx began it.
			if (!this.draft) void this.#ledfx.api.endDraft(draft.id).catch(() => undefined);
			return;
		}
		if (this.draft && draft.revision < this.draft.revision) return; // overtaken
		if (!this.draft) this.#hear(draft.id);
		this.draft = draft;
	}

	#hear(id: string): void {
		this.#stopHearing = this.#ledfx.onDraftChanged(id, () => void this.#refresh());
	}

	#end(): void {
		this.#stopHearing?.();
		this.draft = undefined;
		this.reasons = [];
		this.hasEnded = true;
	}

	#stop(): void {
		this.#isClosed = true;
		clearInterval(this.#timer);
		this.#stopHearing?.();
	}
}

function reasonsOf(error: unknown, sent: Definition): Reason[] {
	const errors = error instanceof ApiError ? error.errors : [];
	return errors.length > 0 ? errorsOf(errors, sent) : [{ message: messageOf(error) }];
}

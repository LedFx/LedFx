import { ApiError, messageOf } from '$lib/api/errors';
import type { VirtualId } from '$lib/api/types';
import type { EffectDraft } from '$lib/api/v2/effect-drafts';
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
	#stopHearing?: () => void;
	#timer: ReturnType<typeof setInterval>;

	/** effect: the saved one that it is to change. The draft begins with the first change. */
	constructor(ledfx: Pick<LedFx, 'api' | 'onDraftChanged'>, effect: string, light: VirtualId) {
		this.#ledfx = ledfx;
		this.#effect = effect;
		this.#light = light;
		this.#timer = setInterval(() => void this.#renew(), RENEW_MS);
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
		if (!this.draft) throw new Error(this.reasons[0]?.message);
	}

	/** In place of the effect, or as a new one under a name. Gives its id. */
	async save(name?: string): Promise<string> {
		if (this.hasEnded) {
			// It is saved all the same, and no light takes it.
			this.#light = null;
			this.hasEnded = false;
		}
		await this.#sync();
		const [reason] = this.reasons;
		if (reason) throw new Error(reason.message);
		const { api } = this.#ledfx;
		const as = name === undefined ? { effect: this.#effect } : { name };
		const id = await api.saveDraft(this.draft!.id, as);
		this.draft = undefined;
		this.#stop();
		return id;
	}

	/** The light goes back to its own effect. */
	end(): void {
		const id = this.draft?.id;
		if (!id) return;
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
		if (this.#isClosed) return;
		const sent = this.#wanted;
		const { api } = this.#ledfx;
		try {
			const { draft } = this;
			this.#take(
				draft
					? await api.changeDraft(draft.id, sent)
					: await api.startDraft(sent, this.#effect, this.#light)
			);
			this.reasons = [];
		} catch (error) {
			if (isGone(error) && this.draft) this.#end();
			else this.reasons = reasonsOf(error, sent);
		}
		await new Promise((done) => setTimeout(done, PAUSE_MS));
	});

	#renew = () => this.#read((id) => this.#ledfx.api.changeDraft(id));
	#refresh = latest(() => this.#read((id) => this.#ledfx.api.draft(id)));

	async #read(ask: (id: string) => Promise<EffectDraft>): Promise<void> {
		if (!this.draft || this.#isClosed) return;
		try {
			this.#take(await ask(this.draft.id));
		} catch (error) {
			// Without an answer nothing is known: the next one tells.
			if (isGone(error)) this.#end();
		}
	}

	#take(draft: EffectDraft): void {
		if (this.#isClosed) {
			// The page went while LedFx began it.
			if (!this.draft) void this.#ledfx.api.endDraft(draft.id).catch(() => undefined);
			return;
		}
		if (this.draft && draft.revision < this.draft.revision) return; // overtaken
		if (!this.draft) {
			this.#stopHearing = this.#ledfx.onDraftChanged(draft.id, () => void this.#refresh());
		}
		this.draft = draft;
	}

	#end(): void {
		this.#stopHearing?.();
		this.draft = undefined;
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

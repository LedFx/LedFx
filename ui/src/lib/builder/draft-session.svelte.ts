import { ApiError, canPass, isGone, messageOf } from '$lib/api/errors';
import type { VirtualId } from '$lib/api/types';
import type { DraftSound, EffectDraft, Shape } from '$lib/api/v2/effect-drafts';
import { m } from '$lib/paraglide/messages.js';
import { latest } from '$lib/state/latest';
import type { LedFx } from '$lib/state/ledfx.svelte';
import { errorsOf, type Definition, type Reason } from './wire';

/** Between two changes, so that dragging a slider doesn't flood LedFx. */
const PAUSE_MS = 50;
/** LedFx ends a draft that nobody renews. */
const RENEW_MS = 50_000;
/** Until a renewal without an answer goes again: a new draft lives for a few seconds only. */
const RETRY_MS = 1000;

/** Keeps LedFx's draft of an effect as it is on the screen, for as long as the page is open. */
export class DraftSession {
	/** How LedFx draws it. Undefined before its first answer, and once it has ended. */
	draft = $state.raw<EffectDraft>();
	/** Why LedFx refused the last change. */
	reasons = $state.raw<readonly Reason[]>([]);
	/** LedFx ended it, as after the browser slept or LedFx started again. */
	hasEnded = $state(false);
	/** What it is to hear, also when it begins anew. */
	sound = $state<DraftSound>('live');

	#ledfx: Pick<LedFx, 'api' | 'onDraftChanged'>;
	#effect: string | null;
	#light: VirtualId | null;
	#shape: Shape;
	#like: VirtualId | null;
	#wanted!: Definition;
	#isClosed = false;
	#isStarting = false;
	#startedOn: VirtualId | null = null;
	/** Counts what is sent. */
	#turn = 0;
	/** Which of them the draft is the answer to. */
	#taken = 0;
	#stopHearing?: () => void;
	#timer: ReturnType<typeof setInterval>;

	/**
	 * effect: the saved one that it is to change, or null for a new one. light: null for none, until show(). shape: to draw it in
	 * meanwhile. like: the light whose effect it is to replace, so it takes the brightness and such from that,
	 * there. The draft begins with the first change.
	 */
	constructor(
		ledfx: Pick<LedFx, 'api' | 'onDraftChanged'>,
		effect: string | null,
		light: VirtualId | null,
		shape: Shape,
		like: VirtualId | null = null
	) {
		this.#ledfx = ledfx;
		this.#effect = effect;
		this.#light = light;
		this.#shape = shape;
		this.#like = like;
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

	/** Lets it hear the real sound, or a made-up beat. */
	async listenTo(sound: DraftSound): Promise<void> {
		const before = this.sound;
		this.sound = sound;
		try {
			await this.#tell((id) => this.#ledfx.api.changeDraft(id, { sound }));
		} catch (error) {
			this.sound = before;
			throw error;
		}
	}

	/** Puts it on a light, or takes it off with null. Rejects when the light can't show it. */
	async show(light: VirtualId | null): Promise<void> {
		if (light) this.#light = light;
		if (!this.draft) {
			if (light) this.hasEnded = false;
			else if (!this.#isStarting) return;
			await this.#sync();
			if (!this.draft) {
				if (!light) return;
				throw new Error(this.reasons[0]?.message);
			}
			// Else it was being started already, for another light or for none.
			if (this.#startedOn === light) return;
		}
		const isMoved = await this.#tell((id) => this.#ledfx.api.moveDraft(id, light));
		if (!isMoved && light) await this.show(light);
	}

	/** In place of the effect, or as a new one under a name, which one that is new needs. Gives the light that runs it now. */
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
			await api.saveDraft(draft.id, name === undefined ? { effect: this.#effect! } : { name });
			return { light: draft.light };
		} catch (error) {
			this.#hear(draft.id);
			if (await this.#tell((id) => api.draft(id)).catch(() => true)) throw error;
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
		try {
			if (!this.draft) await this.#start(sent);
			else if (!(await this.#tell((id) => this.#ledfx.api.changeDraft(id, { definition: sent }))))
				return;
			this.reasons = [];
		} catch (error) {
			this.reasons = reasonsOf(error, sent);
		}
		await new Promise((done) => setTimeout(done, PAUSE_MS));
	});

	async #start(definition: Definition): Promise<void> {
		const { api } = this.#ledfx;
		const light = this.#light;
		const turn = ++this.#turn;
		const on = {
			light,
			sound: this.sound,
			shape: light ? undefined : this.#shape,
			...(light && light === this.#like && { asOnLight: true })
		};
		this.#isStarting = true;
		this.#startedOn = light;
		try {
			const draft = await api
				.startDraft(definition, { ...on, effect: this.#effect })
				.catch((error) => {
					if (!isGone(error)) throw error;
					// Somebody removed the saved effect. The work on it can still become a new one.
					return api.startDraft(definition, { ...on, effect: null });
				});
			if (this.#isClosed || this.hasEnded) {
				// The page went meanwhile.
				void api.endDraft(draft.id).catch(() => undefined);
				return;
			}
			this.#hear(draft.id);
			this.#take(draft, turn);
			void this.#renew();
		} finally {
			this.#isStarting = false;
		}
	}

	/** Until LedFx has answered about this draft. */
	#renew = latest(async () => {
		const id = this.draft?.id;
		while (id && this.draft?.id === id && !this.#isClosed) {
			try {
				await this.#tell(() => this.#ledfx.api.changeDraft(id, { sound: this.sound }));
				return;
			} catch {
				await new Promise((done) => setTimeout(done, RETRY_MS));
			}
		}
	});
	// Without an answer nothing is known: the next one tells.
	#refresh = latest(async () => {
		await this.#tell((id) => this.#ledfx.api.draft(id)).catch(() => undefined);
	});

	/**
	 * Sends something about the draft, and takes the answer. False once LedFx has ended it. What comes
	 * for one that another has replaced meanwhile says nothing about that.
	 */
	async #tell(send: (id: string) => Promise<EffectDraft>): Promise<boolean> {
		const id = this.draft?.id;
		if (!id) return false;
		const turn = ++this.#turn;
		try {
			const answer = await send(id);
			if (this.draft?.id !== id) return false;
			this.#take(answer, turn);
			return true;
		} catch (error) {
			if (this.draft?.id !== id) return false;
			if (!isGone(error)) throw error;
			this.#end();
			return false;
		}
	}

	/** Unless a newer one is there. A light that comes or goes changes no revision, so the turn tells. */
	#take(draft: EffectDraft, turn: number): void {
		const now = this.draft?.revision ?? -1;
		if (draft.revision < now || (draft.revision === now && turn < this.#taken)) return;
		this.#taken = turn;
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
	if (errors.length > 0) return errorsOf(errors, sent);
	return [{ message: messageOf(error), canPass: canPass(error) }];
}

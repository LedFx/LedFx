import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { ApiError } from '$lib/api/errors';
import type { VirtualId } from '$lib/api/types';
import type { EffectDraft, EffectOnLight } from '$lib/api/v2/effect-drafts';
import { DraftSession } from './draft-session.svelte';
import type { Definition } from './wire';

const SHELF = 'vrt_shelf' as VirtualId;
const DESK = 'vrt_desk' as VirtualId;
const STRIP = { pixels: 100, rows: 1 };
const numbered = (width: number): Definition => ({
	version: 1,
	nodes: [{ id: 'a', type: 'waves', params: { width } }],
	output: null
});

/** A LedFx that takes everything, unless a test says otherwise. */
function pretend(on: VirtualId | null = SHELF, like?: EffectOnLight) {
	let revision = 0;
	const answer = (light: VirtualId | null = SHELF): EffectDraft => ({
		id: 'drf_1',
		light,
		lost: null,
		revision: ++revision,
		isStale: false,
		slowed: null,
		slowestNode: null,
		problem: null,
		sound: 'live',
		shape: STRIP
	});
	const api = {
		startDraft: vi.fn(async (_: object, { light }: { light: VirtualId | null }) => answer(light)),
		changeDraft: vi.fn(async (id: string, ...changes: object[]): Promise<EffectDraft> => {
			void changes;
			return { ...answer(session.draft?.light), id };
		}),
		moveDraft: vi.fn(async (_: string, light: VirtualId | null) => answer(light)),
		draft: vi.fn(async () => answer()),
		saveDraft: vi.fn(async () => 'eff_1'),
		endDraft: vi.fn(async () => undefined)
	};
	let tell = () => {};
	const onDraftChanged = (_: string, listener: () => void) => {
		tell = listener;
		return () => (tell = () => {});
	};
	const session = new DraftSession({ api, onDraftChanged } as never, 'eff_1', on, STRIP, like);
	return { api, session, tell: () => tell(), answer };
}
/** A change of nothing, as LedFx gets it. */
const RENEWED = ['drf_1', { sound: 'live' }];
const gone = () => Promise.reject(new ApiError(404, 'There is no such draft.'));

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());
const later = (ms = 200) => vi.advanceTimersByTimeAsync(ms);

test('the first change starts a draft, and what changes meanwhile goes in one request', async () => {
	const { api, session } = pretend();
	for (const width of [1, 2, 3, 4]) session.change(numbered(width));
	await later();
	expect(api.startDraft).toHaveBeenCalledExactlyOnceWith(numbered(1), {
		effect: 'eff_1',
		light: SHELF,
		sound: 'live'
	});
	expect(api.changeDraft.mock.calls).toEqual([RENEWED, ['drf_1', { definition: numbered(4) }]]);
	expect(session.draft?.light).toBe(SHELF);
});

test('it goes on for as long as the page is open', async () => {
	const { api, session } = pretend();
	session.change(numbered(1));
	await later(125_000);
	expect(api.changeDraft.mock.calls).toEqual([RENEWED, RENEWED, RENEWED]);
	session.close();
	expect(api.endDraft).toHaveBeenCalledExactlyOnceWith('drf_1');
	await later(125_000);
	expect(api.changeDraft).toHaveBeenCalledTimes(3);
});

test('a page that goes while LedFx starts the draft leaves none behind', async () => {
	const { api, session } = pretend();
	session.change(numbered(1));
	session.close();
	await later();
	expect(api.endDraft).toHaveBeenCalledExactlyOnceWith('drf_1');
	expect(session.draft).toBeUndefined();
});

test('a refusal is at its setting, and goes with the next change', async () => {
	const { api, session } = pretend();
	session.change(numbered(1));
	await later();
	const loc = ['body', 'definition', 'nodes', 0, 'params', 'width'];
	const errors = [{ loc, msg: 'Too wide.', type: 'x' }];
	api.changeDraft.mockRejectedValueOnce(new ApiError(422, 'Refused', {}, errors as never));
	session.change({ ...numbered(9), nodes: [...numbered(9).nodes, mix], output: 'b' });
	await later();
	expect(session.reasons).toEqual([
		{ message: 'Too wide.', place: { key: 'a', part: 'params', name: 'width' } }
	]);
	const saving = session.save(); // it is taken when asked again
	await later();
	await expect(saving).resolves.toBe(SHELF);
	expect(session.reasons).toEqual([]);
});
const mix = { id: 'b', type: 'layer', inputs: { image: 'a' } };

test('what LedFx refuses is not saved', async () => {
	const { api, session } = pretend();
	api.startDraft.mockRejectedValue(new ApiError(409, 'Shelf is streamed to.'));
	session.change(numbered(1));
	const saving = expect(session.save('Mine')).rejects.toThrow('Shelf is streamed to.');
	await later();
	await saving;
	expect(api.saveDraft).not.toHaveBeenCalled();
});

test('what LedFx couldn’t take for a moment is sent again when it is saved', async () => {
	const { api, session } = pretend();
	session.change(numbered(1));
	await later();
	api.changeDraft.mockRejectedValueOnce(new ApiError(503, 'LedFx is busy.'));
	session.change(numbered(2));
	await later();
	expect(session.reasons).toEqual([{ message: 'LedFx is busy.', canPass: true }]);

	const saving = session.save();
	await later();
	expect(await saving).toBe(SHELF);
	expect(api.changeDraft).toHaveBeenLastCalledWith('drf_1', { definition: numbered(2) });
	expect(api.saveDraft).toHaveBeenCalledOnce();
});

test('LedFx tells that the light does something else', async () => {
	const { api, session, tell, answer } = pretend();
	session.change(numbered(1));
	await later();
	api.draft.mockResolvedValueOnce({ ...answer(null), lost: 'effect' });
	tell();
	await later();
	expect(session.draft).toMatchObject({ light: null, lost: 'effect' });
	await session.show(DESK);
	expect(session.draft?.light).toBe(DESK);
});

test('one that has ended is started again only when somebody asks', async () => {
	const { api, session } = pretend();
	session.change(numbered(1));
	await later();
	api.changeDraft.mockImplementationOnce(gone);
	session.change(numbered(2));
	await later();
	expect(session.hasEnded).toBe(true);
	session.change(numbered(3));
	await later();
	expect(api.startDraft).toHaveBeenCalledTimes(1);
	const showing = session.show(SHELF);
	await later();
	await showing;
	expect(api.startDraft).toHaveBeenLastCalledWith(numbered(3), {
		effect: 'eff_1',
		light: SHELF,
		sound: 'live'
	});
	expect(session.hasEnded).toBe(false);
});

test('it can be saved after it has ended, and no light takes it', async () => {
	const { api, session } = pretend();
	session.change(numbered(1));
	await later();
	session.end();
	const saving = session.save('Mine');
	await later();
	await saving;
	expect(api.startDraft).toHaveBeenLastCalledWith(numbered(1), {
		effect: 'eff_1',
		light: null,
		sound: 'live',
		shape: STRIP
	});
	expect(api.saveDraft).toHaveBeenCalledExactlyOnceWith('drf_1', { name: 'Mine' });
	session.close();
	expect(api.endDraft).toHaveBeenCalledTimes(1);
});

test('nothing is sent until somebody asks for it', async () => {
	const { api, session } = pretend(null);
	session.prepare(numbered(1));
	await later(125_000);
	expect(api.startDraft).not.toHaveBeenCalled();
	const showing = session.show(SHELF);
	await later();
	await showing;
	expect(api.startDraft).toHaveBeenCalledExactlyOnceWith(numbered(1), {
		effect: 'eff_1',
		light: SHELF,
		sound: 'live'
	});
	expect(api.moveDraft).not.toHaveBeenCalled();
});

test('the settings of a light are for that light', async () => {
	const other = 'vrt_2' as VirtualId;
	const blender = { light: SHELF, type: 'blender' };
	for (const [light, asOnLight] of [
		[SHELF, blender],
		[other, blender], // it can get there later
		[null, blender],
		[SHELF, undefined]
	] as const) {
		const { api, session } = pretend(light, asOnLight);
		session.change(numbered(1));
		await later();
		expect(api.startDraft.mock.calls[0]![1]).toMatchObject({ light, asOnLight });
		session.close();
	}
});

test('a light that is chosen while LedFx starts the draft gets it', async () => {
	const { api, session } = pretend(null);
	session.change(numbered(1));
	const showing = session.show(DESK);
	await later();
	await showing;
	expect(api.moveDraft).toHaveBeenCalledExactlyOnceWith('drf_1', DESK);
	expect(session.draft?.light).toBe(DESK);
});

test('a light that somebody else takes at once stays theirs', async () => {
	const { api, session, tell, answer } = pretend(null);
	session.prepare(numbered(1));
	const showing = session.show(SHELF);
	await later(10);
	api.draft.mockResolvedValueOnce({ ...answer(null), lost: 'effect' });
	tell();
	await later();
	await showing;
	expect(api.moveDraft).not.toHaveBeenCalled();
	expect(session.draft).toMatchObject({ light: null, lost: 'effect' });
});

test('an answer that comes late doesn’t take the place of a newer one', async () => {
	const { api, session, tell, answer } = pretend();
	session.change(numbered(1));
	await later();
	const old = answer(null);
	session.change(numbered(2));
	await later();
	const { revision } = session.draft!;
	api.draft.mockResolvedValueOnce(old);
	tell();
	await later();
	expect(session.draft).toMatchObject({ revision, light: SHELF });
});

test('LedFx tells that it has ended', async () => {
	const { api, session, tell } = pretend();
	session.change(numbered(1));
	await later();
	api.draft.mockImplementationOnce(gone);
	tell();
	await later();
	expect(session.hasEnded).toBe(true);
	expect(session.draft).toBeUndefined();
});

test('what fails or answers after the end changes nothing, and nothing starts by itself', async () => {
	for (const last of [gone, async () => ({}) as EffectDraft]) {
		const { api, session } = pretend();
		session.change(numbered(1));
		await later();
		api.changeDraft.mockImplementationOnce(async () => {
			await new Promise((done) => setTimeout(done, 100));
			return last();
		});
		session.change(numbered(2));
		session.change(numbered(3));
		session.end();
		await later();
		expect(session).toMatchObject({ draft: undefined, reasons: [], hasEnded: true });
		expect(api.startDraft).toHaveBeenCalledTimes(1);
		expect(api.endDraft).toHaveBeenCalledTimes(1);
	}
});

test('one that ends just before it is saved is saved, and no light takes it', async () => {
	for (const ends of ['changeDraft', 'saveDraft'] as const) {
		const { api, session } = pretend();
		session.change(numbered(1));
		await later();
		api[ends].mockImplementationOnce(gone);
		if (ends === 'saveDraft') api.draft.mockImplementationOnce(gone);
		const saving = session.save();
		await later(400);
		await expect(saving).resolves.toBe(null);
		expect(api.startDraft).toHaveBeenLastCalledWith(numbered(1), {
			effect: 'eff_1',
			light: null,
			sound: 'live',
			shape: STRIP
		});
	}
});

test('what LedFx refuses to save goes on', async () => {
	const { api, session, tell } = pretend();
	session.change(numbered(1));
	await later();
	api.saveDraft.mockRejectedValueOnce(new ApiError(409, 'The name is taken.'));
	const saving = expect(session.save('Mine')).rejects.toThrow('The name is taken.');
	await later();
	await saving;
	expect(session.draft?.light).toBe(SHELF);
	api.draft.mockClear();
	tell();
	await later();
	expect(api.draft).toHaveBeenCalledTimes(1);
});

test('the end that saving brings is not asked about', async () => {
	const { api, session, tell } = pretend();
	session.change(numbered(1));
	await later();
	api.saveDraft.mockImplementationOnce(async () => {
		tell();
		return 'eff_1';
	});
	const saving = session.save();
	await later();
	await saving;
	expect(api.draft).not.toHaveBeenCalled();
});

test('work on an effect that was removed can become a new one', async () => {
	const { api, session } = pretend();
	session.change(numbered(1));
	await later();
	session.end();
	api.startDraft.mockImplementationOnce(gone);
	const saving = session.save('Rescued');
	await later();
	await saving;
	expect(api.startDraft).toHaveBeenLastCalledWith(numbered(1), {
		effect: null,
		light: null,
		sound: 'live',
		shape: STRIP
	});
	expect(api.saveDraft).toHaveBeenCalledExactlyOnceWith('drf_1', { name: 'Rescued' });
});

test('a page that is left before the first answer leaves none behind, and can come back', async () => {
	const { api, session } = pretend();
	session.change(numbered(1));
	session.end();
	await later();
	expect(api.endDraft).toHaveBeenCalledExactlyOnceWith('drf_1');
	expect(session.hasEnded).toBe(true);
	const showing = session.show(SHELF);
	await later();
	await showing;
	expect(session.draft?.light).toBe(SHELF);
});

test('put back while LedFx still starts it, the light gets its own effect', async () => {
	const { api, session } = pretend();
	session.change(numbered(1));
	const showing = session.show(null);
	await later();
	await showing;
	expect(api.moveDraft).toHaveBeenCalledExactlyOnceWith('drf_1', null);
	expect(session.draft?.light).toBe(null);
});

test('what comes late for a draft says nothing about the one that replaced it', async () => {
	for (const late of [gone, async () => ({ light: DESK }) as EffectDraft]) {
		const { api, session, answer } = pretend();
		session.change(numbered(1));
		await later();
		api.moveDraft.mockImplementationOnce(async () => {
			await new Promise((done) => setTimeout(done, 500));
			return late();
		});
		const moving = session.show(null);
		session.end();
		api.startDraft.mockResolvedValueOnce({ ...answer(), id: 'drf_2' });
		const showing = session.show(SHELF);
		await later(1000);
		await Promise.all([moving, showing]);
		expect(session.draft).toMatchObject({ id: 'drf_2', light: SHELF });
		expect(session.hasEnded).toBe(false);
	}
});

test('of two answers about the light, the one that was asked for last counts', async () => {
	const { api, session, tell } = pretend();
	session.change(numbered(1));
	await later();
	const before = session.draft!;
	api.draft.mockImplementationOnce(async () => {
		await new Promise((done) => setTimeout(done, 300));
		return before;
	});
	tell();
	api.moveDraft.mockResolvedValueOnce({ ...before, light: null });
	await session.show(null);
	await later(500);
	expect(session.draft?.light).toBe(null);
});

test('a new draft lives for seconds, so its first renewal goes again until LedFx answers', async () => {
	const { api, session } = pretend();
	api.changeDraft.mockRejectedValueOnce(new ApiError(500, 'Busy.'));
	session.change(numbered(1));
	await later(1500);
	expect(api.changeDraft.mock.calls).toEqual([RENEWED, RENEWED]);
	expect(session.reasons).toEqual([]);
	expect(session.draft?.light).toBe(SHELF);
});

test('a page that goes during the first renewal ends the draft', async () => {
	const { api, session } = pretend();
	api.changeDraft.mockImplementationOnce(() => new Promise(() => {}));
	session.change(numbered(1));
	await later();
	session.end();
	expect(api.endDraft).toHaveBeenCalledExactlyOnceWith('drf_1');
});

test('a renewal that comes too late ends the draft, and starts no other', async () => {
	const { api, session } = pretend();
	api.changeDraft.mockImplementationOnce(gone);
	session.change(numbered(1));
	await later();
	expect(session.hasEnded).toBe(true);
	expect(api.startDraft).toHaveBeenCalledOnce();
});

test('it hears a made-up beat when asked to, also when it begins anew', async () => {
	const { api, session } = pretend();
	session.change(numbered(1));
	await later();
	await session.listenTo('test');
	expect(api.changeDraft).toHaveBeenLastCalledWith('drf_1', { sound: 'test' });
	api.changeDraft.mockRejectedValueOnce(new ApiError(500, 'Busy.'));
	await expect(session.listenTo('live')).rejects.toThrow('Busy.');
	expect(session.sound).toBe('test');

	session.end();
	void session.show(SHELF);
	await later();
	expect(api.startDraft).toHaveBeenLastCalledWith(numbered(1), {
		effect: 'eff_1',
		light: SHELF,
		sound: 'test'
	});
});

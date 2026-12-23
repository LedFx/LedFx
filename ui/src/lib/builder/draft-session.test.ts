import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { ApiError } from '$lib/api/errors';
import type { VirtualId } from '$lib/api/types';
import type { EffectDraft } from '$lib/api/v2/effect-drafts';
import { DraftSession } from './draft-session.svelte';
import type { Definition } from './wire';

const SHELF = 'vrt_shelf' as VirtualId;
const DESK = 'vrt_desk' as VirtualId;
const numbered = (width: number): Definition => ({
	version: 1,
	nodes: [{ id: 'a', type: 'waves', params: { width } }],
	output: null
});

/** A LedFx that takes everything, unless a test says otherwise. */
function pretend() {
	let revision = 0;
	const answer = (light: VirtualId | null = SHELF): EffectDraft => ({
		id: 'drf_1',
		light,
		lost: null,
		revision: ++revision,
		isStale: false,
		slowed: null,
		problem: null
	});
	const api = {
		startDraft: vi.fn(async (_: object, _effect: string, light: VirtualId | null) => answer(light)),
		changeDraft: vi.fn(async () => answer()),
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
	const session = new DraftSession({ api, onDraftChanged } as never, 'eff_1', SHELF);
	return { api, session, tell: () => tell(), answer };
}
const gone = () => Promise.reject(new ApiError(404, 'There is no such draft.'));

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());
const later = (ms = 200) => vi.advanceTimersByTimeAsync(ms);

test('the first change starts a draft, and what changes meanwhile goes in one request', async () => {
	const { api, session } = pretend();
	for (const width of [1, 2, 3, 4]) session.change(numbered(width));
	await later();
	expect(api.startDraft).toHaveBeenCalledExactlyOnceWith(numbered(1), 'eff_1', SHELF);
	expect(api.changeDraft).toHaveBeenCalledExactlyOnceWith('drf_1', numbered(4));
	expect(session.draft?.light).toBe(SHELF);
});

test('it goes on for as long as the page is open', async () => {
	const { api, session } = pretend();
	session.change(numbered(1));
	await later(125_000);
	expect(api.changeDraft.mock.calls).toEqual([['drf_1'], ['drf_1']]);
	session.close();
	expect(api.endDraft).toHaveBeenCalledExactlyOnceWith('drf_1');
	await later(125_000);
	expect(api.changeDraft).toHaveBeenCalledTimes(2);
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
	await expect(saving).resolves.toBe('eff_1');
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
	expect(api.startDraft).toHaveBeenLastCalledWith(numbered(3), 'eff_1', SHELF);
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
	expect(api.startDraft).toHaveBeenLastCalledWith(numbered(1), 'eff_1', null);
	expect(api.saveDraft).toHaveBeenCalledExactlyOnceWith('drf_1', { name: 'Mine' });
	session.close();
	expect(api.endDraft).toHaveBeenCalledTimes(1);
});

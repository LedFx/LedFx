import { expect, test } from 'vitest';
import type { DeviceId, Segment, Virtual } from '$lib/api/types';
import { LayoutDraft } from './layout-draft.svelte';

const STRIP = 'strip' as DeviceId;
const part = (start: number, end: number): Segment => ({
	device_id: STRIP,
	start,
	end,
	invert: false
});
const light = (segments: Segment[], rows = 1) => ({ segments, config: { rows } }) as Virtual;

test('says when the layout changed under a change, and not for that change itself', () => {
	let stored = $state.raw(light([part(0, 9)]));
	const draft = new LayoutDraft(
		() => stored,
		() => 20
	);
	stored = light([part(0, 9)]); // Read again, the same.
	expect(draft.isStale).toBe(false);

	const [block] = draft.current.blocks;
	draft.changeBlock(0, { ...block!, first: 5 });
	expect(draft.isStale).toBe(false);
	stored = light([part(0, 14)]);
	expect(draft.isStale).toBe(true);
	stored = light([part(5, 14)]); // What saving sends.
	expect(draft.isStale).toBe(false);
	stored = light([part(5, 14)], 2);
	expect(draft.isStale).toBe(true);
	draft.discard();
	expect(draft.isStale).toBe(false);
});

test('redo does again what undo took back, until something else is changed', () => {
	const stored = light([part(0, 9)]);
	const draft = new LayoutDraft(
		() => stored,
		() => 20
	);
	const firstLed = () => draft.current.blocks[0]!.first;
	const changeTo = (first: number) => draft.changeBlock(0, { ...draft.current.blocks[0]!, first });
	changeTo(2);
	changeTo(5);
	draft.undo();
	draft.undo();
	expect([firstLed(), draft.isChanged, draft.canRedo]).toEqual([0, false, true]);
	draft.redo();
	expect([firstLed(), draft.isChanged]).toEqual([2, true]);
	draft.redo();
	expect([firstLed(), draft.canRedo]).toEqual([5, false]);
	draft.undo();
	changeTo(7);
	expect(draft.canRedo).toBe(false);
});

test('what is dragged on after an undo can be undone too', () => {
	const stored = light([part(0, 9)]);
	const draft = new LayoutDraft(
		() => stored,
		() => 20
	);
	const drag = (x: number, goesOn: boolean) =>
		draft.changeBlock(0, { ...draft.current.blocks[0]!, x }, { goesOn });
	drag(1, false);
	drag(2, true);
	draft.undo();
	expect(draft.isChanged).toBe(false);
	drag(3, true);
	expect(draft.canUndo).toBe(true);
	draft.undo();
	expect([draft.current.blocks[0]!.x, draft.isChanged]).toEqual([0, false]);
});

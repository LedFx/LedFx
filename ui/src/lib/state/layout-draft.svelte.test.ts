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

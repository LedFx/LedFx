import { expect, test, vi } from 'vitest';
import { v2 } from '../http';
import { getEffectNodes } from './effect-definitions';

vi.mock('../http');

test('tells the kinds of layer from what mixes them, and gives the sources their times', async () => {
	const node = (type: string, inputs: string[]) => ({
		type,
		name: type,
		help: '',
		suits: 'both',
		schema: {},
		inputs: inputs.map((name) => ({ name }))
	});
	const kick = { id: 'kick', name: 'Kick', help: 'A drum', kind: 'hit', rise_ms: 0, fall_ms: 300 };
	vi.mocked(v2.GET).mockResolvedValue({
		nodes: [node('waves', []), node('layer', ['below', 'image'])],
		sources: [kick]
	} as never);

	const { types, mixing, signals } = await getEffectNodes();
	expect(types.map(({ id }) => id)).toEqual(['waves']);
	expect(mixing.id).toBe('layer');
	expect(signals).toEqual([
		{ id: 'kick', name: 'Kick', help: 'A drum', kind: 'hit', riseMs: 0, fallMs: 300 }
	]);
});

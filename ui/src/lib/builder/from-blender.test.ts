import { expect, test } from 'vitest';
import { layersOf } from './from-blender';
import { fromDefinition, toDefinition } from './wire';

const smoke = { type: 'smoke2d', config: { brightness: 0.5, blur: 2 } };
const plasma = { type: 'plasma2d', config: {} };
const text = { type: 'texter2d', config: { text: 'Hi', brightness: 0.8 } };
const blender = (config: object, parts = {}) =>
	({
		config: { brightness: 1, invert_mask: false, mask_cutoff: 1, ...config },
		parts: { mask: text, foreground: smoke, background: plasma, ...parts }
	}) as never;
const asLayers = (effect: never) => layersOf(effect, 'New', (part) => part);

test('the foreground lies over the background, with the mask', () => {
	const look = asLayers(blender({ invert_mask: true, mask_cutoff: 0.4 }))!;
	const [foreground, background] = look.layers;
	expect(look.layers).toHaveLength(2);
	expect(foreground).toMatchObject({ name: 'foreground', invertMask: true, maskCutoff: 0.4 });
	expect(foreground!.effect).toEqual(smoke);
	expect(foreground!.mask!.effect).toEqual(text);
	expect(background!.effect!.type).toBe('plasma2d');
	expect(background!.mask).toBeUndefined();
	// LedFx takes it, and the editor opens it again.
	expect(fromDefinition(toDefinition(look), 'New')?.layers).toEqual(look.layers);
});

test('both are as dark as the Blender made them, and the mask stays as it is', () => {
	const [foreground, background] = asLayers(blender({ brightness: 0.5 }))!.layers;
	expect(foreground!.effect!.config!.brightness).toBe(0.25);
	expect(background!.effect!.config!.brightness).toBe(0.5);
	expect(foreground!.mask!.effect!.config!.brightness).toBe(0.8);
});

test('a background that the Blender never showed stays out of sight', () => {
	const red = { background_color: '#ff0000' };
	const additive = { ...red, background_mode: 'additive' };
	const overwrite = { ...red, background_mode: 'overwrite' };
	const look = asLayers(
		blender(
			{},
			{
				mask: { type: 'texter2d', config: additive },
				foreground: { type: 'texter2d', config: overwrite },
				background: { type: 'waterfall2d', config: additive }
			}
		)
	)!;
	const [foreground, background] = look.layers;
	expect(foreground!.mask!.effect!.config).toMatchObject({ background_color: '#000000' });
	expect(foreground!.effect!.config).toMatchObject(overwrite);
	expect(background!.effect!.config).toMatchObject(additive); // it draws that itself
	// Nor is it of a strip's effect, whose background did show.
	const strip = asLayers(blender({}, { background: { type: 'rainbow', config: red } }))!;
	expect(strip.layers[1]!.effect!.config).toMatchObject(red);
});

test('one that still misses an effect is not turned into layers', () => {
	expect(asLayers(blender({}, { background: null }))).toBeUndefined();
});

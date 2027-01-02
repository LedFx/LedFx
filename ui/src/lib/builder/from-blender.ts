import type { Effect } from '$lib/api/types';
import { EFFECT, MAIN_GRADIENT, newLayer, newMask, type Look, type ShownEffect } from './look';

/** The type of the effect that mixes two others by a third. */
export const BLENDER = 'blender';

/** These draw their background themselves, so a Blender shows it. */
const WITH_OWN_BACKGROUND = ['waterfall2d'];

/**
 * A matrix effect in a Blender never had the background color that is mixed into its whole picture. In a
 * layer it has, so there the color is black: nobody has seen another one.
 */
function asSeen({ type, config }: Effect): ShownEffect {
	const isLeftOut = config.background_mode === 'additive' && !WITH_OWN_BACKGROUND.includes(type);
	return { type, config: { ...config, ...(isLeftOut && { background_color: '#000000' }) } };
}

/**
 * A Blender as layers: its foreground with the mask, over its background. What every effect has, such as
 * the brightness, is each light's own, so it isn't in here. New colors for all lights go to the
 * foreground, or else to the background. nameOf: what people call each of its parts. hasGradient: whether
 * an effect has that setting. undefined: one of them is still to be chosen.
 */
export function layersOf(
	{ config, parts }: Pick<Effect, 'config' | 'parts'>,
	name: string,
	nameOf: (part: string) => string,
	hasGradient: (type: string) => boolean
): Look | undefined {
	const { mask, foreground, background } = parts ?? {};
	if (!mask || !foreground || !background) return undefined;
	const over = {
		...newLayer(EFFECT),
		name: nameOf('foreground'),
		effect: asSeen(foreground),
		mask: {
			...newMask(EFFECT),
			name: nameOf('mask'),
			effect: asSeen(mask)
		},
		invertMask: !!config.invert_mask,
		maskCutoff: Number(config.mask_cutoff ?? 1)
	};
	const under = { ...newLayer(EFFECT), name: nameOf('background'), effect: asSeen(background) };
	const layers = [over, under];
	const colored = layers.find(({ effect }) => hasGradient(effect.type));
	const setting = { param: EFFECT, setting: 'gradient' };
	const dials = colored ? [{ id: MAIN_GRADIENT, node: colored.key, ...setting }] : [];
	return { name, layers, dials };
}

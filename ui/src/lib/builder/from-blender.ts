import type { Effect } from '$lib/api/types';
import { EFFECT, newLayer, newMask, type Look, type ShownEffect } from './look';

/** The type of the effect that mixes two others by a third. */
export const BLENDER = 'blender';

/**
 * A Blender as layers, which look the same: its foreground with the mask, over its background. Flip and
 * Mirror are each light's own, also for what a person built. nameOf: what people call each of its parts.
 * undefined: one of them is still to be chosen.
 */
export function layersOf(
	{ config, parts }: Pick<Effect, 'config' | 'parts'>,
	name: string,
	nameOf: (part: string) => string
): Look | undefined {
	const { mask, foreground, background } = parts ?? {};
	if (!mask || !foreground || !background) return undefined;
	// A layer has no brightness, so each of the two effects takes that of the Blender.
	const dimmed = ({ type, config: own }: Effect): ShownEffect => {
		const brightness = Number(own.brightness ?? 1) * Number(config.brightness ?? 1);
		return { type, config: { ...own, brightness: Number(brightness.toFixed(3)) } };
	};
	const over = {
		...newLayer(EFFECT),
		name: nameOf('foreground'),
		effect: dimmed(foreground),
		mask: {
			...newMask(EFFECT),
			name: nameOf('mask'),
			effect: { type: mask.type, config: mask.config }
		},
		invertMask: !!config.invert_mask,
		maskCutoff: Number(config.mask_cutoff ?? 1)
	};
	const under = { ...newLayer(EFFECT), name: nameOf('background'), effect: dimmed(background) };
	return { name, layers: [over, under], dials: [] };
}

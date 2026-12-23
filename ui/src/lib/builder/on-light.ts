import type { SavedEffect, Virtual } from '$lib/api/types';
import type { Field } from '$lib/schema/fields';
import { same, withDials, type Look } from './look';
import { fromDefinition } from './wire';

/**
 * A saved effect as it was saved, and with the settings that a light has for it now. They are the same
 * object when nothing differs. own: those settings, by dial. undefined: it can't be shown as layers.
 */
export function lookOn(
	effect: SavedEffect,
	light: Virtual,
	fields: readonly Field[]
): { saved: Look; now: Look; own: Readonly<Record<string, unknown>> } | undefined {
	const saved = fromDefinition(effect.definition, effect.name);
	if (!saved) return undefined;
	if (light.effect?.type !== effect.id) return { saved, now: saved, own: {} };
	const { config } = light.effect;
	const changed = fields.filter((field) => !same(config[field.key], field.default));
	const own = Object.fromEntries(changed.map(({ key }) => [key, config[key]]));
	return { saved, now: withDials(saved, own), own };
}

// From "LedFx is running" to lights that react to music. What is done follows from what LedFx has.
import { m } from '$lib/paraglide/messages.js';
import type { Address } from '$lib/router.svelte';
import type { LedFx } from '$lib/state/ledfx.svelte';

export const hasInput = ({ audio }: LedFx) =>
	audio.chosen !== undefined && audio.state !== 'failed';
export const hasEffect = ({ virtuals }: LedFx) => virtuals.some(({ effect }) => effect);

export interface Step {
	title: string;
	/** What it is for. */
	about: string;
	isDone: boolean;
	/** What its button says. */
	action: string;
	/** Where the button leads. Without it, the step is to save a scene. */
	to?: Address;
}

export function firstSteps(ledfx: LedFx): Step[] {
	const [light] = ledfx.virtuals;
	return [
		{
			title: m.first_steps_device(),
			about: m.first_steps_device_about(),
			isDone: ledfx.devices.length > 0,
			action: m.page_add_device(),
			to: { name: 'add-device' }
		},
		{
			title: m.first_steps_sound(),
			about: m.first_steps_sound_about(),
			isDone: hasInput(ledfx),
			action: m.first_steps_sound_action(),
			to: { name: 'audio' }
		},
		{
			title: m.first_steps_effect(),
			about: m.first_steps_effect_about(),
			isDone: hasEffect(ledfx),
			action: m.first_steps_effect_action(),
			to: light ? { name: 'light', id: light.id } : { name: 'lights' }
		},
		{
			title: m.first_steps_scene(),
			about: m.first_steps_scene_about(),
			isDone: ledfx.scenes.length > 0,
			action: m.first_steps_scene_action()
		}
	];
}

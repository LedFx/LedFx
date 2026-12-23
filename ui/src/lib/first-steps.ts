// From "LedFx is running" to lights that react to music. What is done follows from what LedFx has.
import { m } from '$lib/paraglide/messages.js';
import type { Address } from '$lib/router.svelte';
import type { LedFx } from '$lib/state/ledfx.svelte';
import { isReal } from './on-screen';
import { inWords } from '$lib/text';

/** One is chosen, is there, and can be listened to. */
export const hasInput = ({ audio }: LedFx): boolean =>
	!!audio.chosen?.available && audio.state !== 'failed';
export const hasEffect = ({ virtuals }: LedFx) => virtuals.some(({ effect }) => effect);

/** As many as are named. The rest is counted. */
const MOST = 2;
function foundOnes({ offers }: LedFx): string | undefined {
	if (offers.length === 0) return undefined;
	const rest = offers.length - MOST;
	const names = offers.slice(0, MOST).map(({ name }) => m.shared_quoted({ name }));
	if (rest > 0) names.push(m.shared_and_more({ count: rest }));
	return m.first_steps_device_found({ names: inWords(names) });
}

export interface Step {
	/** What it needs is there. */
	isReady: boolean;
	/** LedFx can do the rest without it. */
	canWait?: boolean;
	title: string;
	/** What it is for. */
	about: string;
	isDone: boolean;
	/** What its button says. */
	action: string;
	/** Where the button leads, or which dialog it opens. */
	to: Address | 'new light' | 'save scene';
}

export function firstSteps(ledfx: LedFx): Step[] {
	const [light] = ledfx.virtuals;
	return [
		{
			title: m.first_steps_device(),
			about: foundOnes(ledfx) ?? m.first_steps_device_about(),
			isReady: true,
			// One on the screen is enough to go on with.
			canWait: ledfx.devices.length > 0,
			isDone: ledfx.devices.some(isReal),
			action: m.page_add_device(),
			to: { name: 'add-device' }
		},
		{
			title: m.first_steps_sound(),
			about: m.first_steps_sound_about(),
			isReady: true,
			// This computer has nothing to choose from.
			canWait: ledfx.audio.inputs.length === 0,
			isDone: hasInput(ledfx),
			action: m.first_steps_sound_action(),
			to: { name: 'audio' }
		},
		{
			title: m.first_steps_effect(),
			about: m.first_steps_effect_about(),
			isReady: ledfx.devices.length > 0,
			isDone: hasEffect(ledfx),
			// Somebody may have removed the light that came with the device.
			...(light
				? { action: m.first_steps_effect_action(), to: { name: 'light', id: light.id } }
				: { action: m.shared_new_light(), to: 'new light' })
		},
		{
			title: m.first_steps_scene(),
			about: m.first_steps_scene_about(),
			isReady: hasEffect(ledfx),
			isDone: ledfx.scenes.length > 0,
			action: m.first_steps_scene_action(),
			to: 'save scene'
		}
	];
}

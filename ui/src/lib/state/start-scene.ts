import { toast } from 'svelte-sonner';
import type { Scene, VirtualId } from '$lib/api/types';
import { m } from '$lib/paraglide/messages.js';
import { tellSwitchedOff } from '$lib/switched-off';
import { whyNot } from '$lib/text';
import type { LedFx } from './ledfx.svelte';

/** Starts a scene, and says which lights it couldn't set and which it switched off. */
export async function startScene(ledfx: LedFx, { id, name }: Scene): Promise<void> {
	const { missed, switchedOff } = await ledfx.api.startScene(id);
	tellSwitchedOff(ledfx, switchedOff);
	if (missed.length > 0) {
		const nameOf = (light: VirtualId) => ledfx.virtual(light)?.name ?? m.shared_removed_light();
		toast.warning(m.scene_card_missed({ name }), { description: whyNot(missed, nameOf) });
	}
}

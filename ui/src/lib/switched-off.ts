import { toast } from 'svelte-sonner';
import type { SwitchedOff, Virtual, VirtualId } from './api/types';
import { m } from './paraglide/messages.js';
import { attempt } from './state/attempt';
import type { LedFx } from './state/ledfx.svelte';
import { inWords } from './text';

/** Which light took the place of one that is off, while it still has it. */
export function tookOver(light: Virtual, lights: readonly Virtual[]): Virtual | undefined {
	const by = light.off_because?.by_virtual_id;
	return light.active ? undefined : lights.find(({ id, active }) => id === by && active);
}

export const whyOff = (reason: SwitchedOff['reason'], name: string) =>
	reason === 'same_leds'
		? m.switched_off_same_leds({ name })
		: m.switched_off_same_device({ name });

/** Says which lights went off by what somebody did to another, with a way back. */
export function tellSwitchedOff(ledfx: LedFx, off: readonly SwitchedOff[]): void {
	const [first] = off;
	if (!first) return;
	const nameOf = (id: VirtualId) => ledfx.nameOf(id) ?? m.shared_removed_light();
	const { by_virtual_id: by, reason } = first;
	const isOne = off.every((each) => each.by_virtual_id === by && each.reason === reason);
	const names = inWords(
		off.map(({ virtual_id: id }) => {
			const name = ledfx.nameOf(id);
			return name === undefined ? m.shared_removed_light() : m.shared_quoted({ name });
		})
	);
	toast.info(m.switched_off_title({ count: off.length, names }), {
		description: isOne ? whyOff(reason, nameOf(by)) : m.switched_off_by_others(),
		duration: 10_000,
		// Those that took their place go off again by that, which nobody has to be told.
		action: { label: m.switched_off_back(), onClick: () => void switchBackOn(ledfx, off) }
	});
}

async function switchBackOn(ledfx: LedFx, off: readonly SwitchedOff[]): Promise<void> {
	for (const { virtual_id: id } of off) {
		const name = ledfx.nameOf(id) ?? m.shared_removed_light();
		await attempt(m.quick_switch_stays_off({ name }), () => ledfx.api.turn(id, true));
	}
}

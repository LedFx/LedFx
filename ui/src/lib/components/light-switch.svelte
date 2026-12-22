<!-- Turns a light on or off. Off keeps its effect. -->
<script lang="ts">
	import type { Virtual } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { tellSwitchedOff } from '$lib/switched-off';
	import QuickSwitch from './quick-switch.svelte';

	let { light, class: className }: { light: Virtual; class?: string } = $props();
	const ledfx = useLedFx();

	// A light that never had an effect has nothing to show.
	const canTurnOn = $derived(
		light.active || light.effect !== null || light.last_effect_type !== null
	);
</script>

<QuickSwitch
	name={light.name}
	isOn={light.active}
	turn={async (on) => tellSwitchedOff(ledfx, await ledfx.api.turn(light.id, on))}
	disabled={!canTurnOn}
	title={canTurnOn ? undefined : m.light_switch_no_effect()}
	class={className}
/>

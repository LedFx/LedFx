<!-- Makes all lights dark, and brings back what runs on them. -->
<script lang="ts">
	import LightbulbIcon from '@lucide/svelte/icons/lightbulb';
	import LightbulbOffIcon from '@lucide/svelte/icons/lightbulb-off';
	import { Button, type ButtonProps } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';

	let { size = 'lg', class: className }: Pick<ButtonProps, 'size' | 'class'> = $props();
	const ledfx = useLedFx();

	let busy = $state(false);
	async function toggle() {
		const off = !ledfx.lightsOff;
		busy = true;
		const failure = off ? m.lights_off_cant() : m.lights_off_cant_undo();
		await attempt(failure, () => ledfx.api.setLightsOff(off));
		busy = false;
	}
</script>

<Button
	variant={ledfx.lightsOff ? 'default' : 'outline'}
	{size}
	class={className}
	disabled={busy}
	title={ledfx.lightsOff ? undefined : m.lights_off_about()}
	onclick={toggle}
>
	{#if ledfx.lightsOff}<LightbulbIcon />{:else}<LightbulbOffIcon />{/if}
	<!-- As wide with either, so that it stays under the finger. -->
	<span class="in-turns text-left">
		<span class={{ invisible: !ledfx.lightsOff }}>{m.lights_off_undo()}</span>
		<span class={{ invisible: ledfx.lightsOff }}>{m.lights_off_button()}</span>
	</span>
</Button>

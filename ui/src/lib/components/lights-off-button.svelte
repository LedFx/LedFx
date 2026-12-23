<!-- Makes all lights dark, and brings back what runs on them. -->
<script lang="ts">
	import LightbulbIcon from '@lucide/svelte/icons/lightbulb';
	import LightbulbOffIcon from '@lucide/svelte/icons/lightbulb-off';
	import { Button, type ButtonProps } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';

	interface Props {
		size?: ButtonProps['size'];
		ondone?: () => void;
	}
	let { size = 'lg', ondone }: Props = $props();
	const ledfx = useLedFx();

	let busy = $state(false);
	async function toggle() {
		const off = !ledfx.lightsOff;
		busy = true;
		const failure = off ? m.lights_off_cant() : m.lights_off_cant_undo();
		const done = await attempt(failure, () => ledfx.api.setLightsOff(off));
		busy = false;
		if (done) ondone?.();
	}
</script>

<Button
	variant={ledfx.lightsOff ? 'default' : 'outline'}
	{size}
	disabled={busy}
	title={ledfx.lightsOff ? undefined : m.lights_off_about()}
	onclick={toggle}
>
	{#if ledfx.lightsOff}<LightbulbIcon />{m.lights_off_undo()}{:else}<LightbulbOffIcon
		/>{m.lights_off_button()}{/if}
</Button>

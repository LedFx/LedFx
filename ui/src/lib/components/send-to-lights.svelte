<!-- Whether LedFx sends to the lights at all. Off, another program can have them. -->
<script lang="ts">
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import SwitchBox from './switch-box.svelte';

	const ledfx = useLedFx();
</script>

<SwitchBox
	title={m.send_to_lights_title()}
	isOn={!ledfx.paused}
	turn={(on) => ledfx.api.setPaused(!on)}
>
	{#snippet about()}
		<ParaglideMessage message={m.send_to_lights_about}>
			{#snippet link({ children })}
				<a href={href({ name: 'lights' })} class="text-link">{@render children?.()}</a>
			{/snippet}
		</ParaglideMessage>
	{/snippet}
</SwitchBox>

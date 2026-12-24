<!-- Whether LedFx sends to the lights at all. Off, another program can have them. -->
<script lang="ts">
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import QuickSwitch from './quick-switch.svelte';

	const ledfx = useLedFx();
</script>

<section class="flex items-center gap-4 panel p-4 md:p-5" aria-labelledby="sending">
	<div class="min-w-0 flex-1 text-sm">
		<h2 id="sending" class="text-base font-medium">{m.send_to_lights_title()}</h2>
		<p class="text-muted-foreground">
			<ParaglideMessage message={m.send_to_lights_about}>
				{#snippet link({ children })}
					<a href={href({ name: 'lights' })} class="text-link">{@render children?.()}</a>
				{/snippet}
			</ParaglideMessage>
		</p>
	</div>
	<QuickSwitch
		name={m.send_to_lights_title()}
		isOn={!ledfx.paused}
		turn={(on) => ledfx.api.setPaused(!on)}
	/>
</section>

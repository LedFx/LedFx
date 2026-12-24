<!-- For a light that is only on the screen: whether LedFx hears any sound, and the way to real LEDs. -->
<script lang="ts">
	import Trash2Icon from '@lucide/svelte/icons/trash-2';
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import type { Device } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { hasInput } from '$lib/first-steps';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import NoticeBox from './notice-box.svelte';
	import RemoveDevice from './remove-device.svelte';

	let { device }: { device: Device } = $props();
	let removing = $state(false);
	const ledfx = useLedFx();

	// LedFx listens only while an effect needs it.
	const heard = $derived(
		{
			running: m.on_screen_hears,
			silent: m.on_screen_silence,
			idle: m.on_screen_idle,
			failed: undefined
		}[ledfx.audio.state ?? 'failed']
	);
</script>

<NoticeBox class="flex flex-wrap items-center gap-x-6 gap-y-3">
	<div class="min-w-48 flex-1">
		<p class="font-medium">{m.on_screen_about()}</p>
		<p role="status" class="text-muted-foreground">
			{#if hasInput(ledfx)}
				{heard?.()}
			{:else}
				<ParaglideMessage message={m.on_screen_deaf}>
					{#snippet link({ children })}
						<a href={href({ name: 'audio' })} class="text-link">{@render children?.()}</a>
					{/snippet}
				</ParaglideMessage>
			{/if}
		</p>
	</div>
	<div class="flex flex-wrap gap-2">
		<Button size="lg" href={href({ name: 'add-device' })}>{m.page_add_device()}</Button>
		<Button variant="destructive" size="lg" onclick={() => (removing = true)}>
			<Trash2Icon />{m.action_remove()}
		</Button>
	</div>
</NoticeBox>
<RemoveDevice bind:open={removing} {device} next={{ name: 'lights' }} />

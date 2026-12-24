<script lang="ts">
	import type { Virtual } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { tookOver } from '$lib/switched-off';
	import LightPreview from './light-preview.svelte';
	import LightSwitch from './light-switch.svelte';
	import StatusText from './status-text.svelte';

	let { light }: { light: Virtual } = $props();
	const ledfx = useLedFx();

	const effectName = $derived(
		light.effect ? ledfx.effectName(light.effect.type) : m.light_card_no_effect()
	);
	const other = $derived(tookOver(light, ledfx.virtuals));
	const offline = $derived(ledfx.devicesOf(light).filter((device) => !device.online));
</script>

<article
	class="relative overflow-hidden panel transition-colors focus-within:border-ring hover:border-ring"
>
	<LightPreview {light} />
	<div class="flex items-center gap-3 border-t p-4">
		<div class="min-w-0 flex-1">
			<h2 class="truncate font-medium">
				<!-- The link covers the card; the switch lies above it. -->
				<a
					href={href({ name: 'light', id: light.id })}
					class="outline-none after:absolute after:inset-0"
				>
					{light.name}
				</a>
			</h2>
			<p class="truncate text-sm text-muted-foreground">
				{#if offline.length > 0}
					<StatusText tone="bad" text={m.shared_devices_offline({ count: offline.length })} />
				{:else if other}
					{m.light_card_taken_over({ name: other.name })}
				{:else}
					{light.draft ? m.light_card_trying() : effectName}
				{/if}
			</p>
		</div>
		<LightSwitch {light} class="relative" />
	</div>
</article>

<!-- The messages that start scenes: their names. -->
<script lang="ts">
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import type { Integration, Scene } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { keptOrder } from '$lib/text';
	import CopyButton from './copy-button.svelte';

	let { of: integration }: { of: Integration } = $props();
	const ledfx = useLedFx();
	const inOrder = keptOrder<Scene>();
	const topic = $derived(`${integration.config.topic}/SCENE`);
</script>

<div class="panel text-sm">
	<div class="flex items-center gap-3 p-4 md:px-5">
		<p class="min-w-0 flex-1 text-muted-foreground">
			<ParaglideMessage message={m.mqtt_messages_send} inputs={{ topic }}>
				{#snippet code({ children })}
					<code translate="no" class="break-all text-foreground">{@render children?.()}</code>
				{/snippet}
			</ParaglideMessage>
		</p>
		<CopyButton text={topic} label={m.mqtt_messages_copy_topic()} />
	</div>
	<ul class="divide-y border-t">
		{#each inOrder(ledfx.scenes) as scene (scene.id)}
			<li class="flex items-center gap-3 px-4 py-2.5 md:px-5">
				<span class="min-w-0 flex-1 truncate font-medium">{scene.name}</span>
				<CopyButton text={scene.name} label={m.mqtt_messages_copy_scene({ name: scene.name })} />
			</li>
		{:else}
			<li class="p-4 text-muted-foreground md:px-5">
				{m.mqtt_messages_no_scenes()}
			</li>
		{/each}
	</ul>
</div>

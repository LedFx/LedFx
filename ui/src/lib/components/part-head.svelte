<!-- Above the settings of an effect's part: which one it is, and where else a change of it shows. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import type { Part } from '$lib/parts';
	import { firstNames } from '$lib/text';
	import LightPreview from './light-preview.svelte';
	import LightSwitch from './light-switch.svelte';

	let { part }: { part: Part } = $props();
	let title = $state<HTMLElement>();
	export const focus = () => title?.focus({ preventScroll: true });
</script>

<div class="mb-4 grid gap-3 border-b pb-4">
	<div class="flex items-center gap-3">
		{#if part.effect || !part.isOwn}
			<div class="w-28 shrink-0">
				<LightPreview light={part.light} part={part.isOwn ? part : undefined} small />
			</div>
		{/if}
		<div class="min-w-0 flex-1">
			<h2 bind:this={title} tabindex="-1" class="truncate font-semibold">{part.label}</h2>
			{#if !part.isOwn}
				<p class="truncate text-sm text-muted-foreground">{part.light.name}</p>
			{/if}
		</div>
		{#if !part.isOwn}<LightSwitch light={part.light} />{/if}
	</div>
	{#if part.hasLeds}
		<p class="text-sm">{m.part_head_leds({ name: part.light.name })}</p>
	{/if}
	{#if part.alsoIn.length > 0}
		<p class="text-sm">
			{m.part_head_shared({ count: part.alsoIn.length, names: firstNames(part.alsoIn, 2) })}
		</p>
	{/if}
</div>

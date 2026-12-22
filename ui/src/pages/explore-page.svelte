<script lang="ts">
	import CheckIcon from '@lucide/svelte/icons/check';
	import PageHeader from '$lib/components/page-header.svelte';
	import { featureGroups } from '$lib/features';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';

	const ledfx = useLedFx();
	const groups = $derived(featureGroups(ledfx).filter(({ features }) => features.length > 0));
</script>

<PageHeader title={m.page_explore()} summary={m.explore_page_about()} />

<div class="grid gap-10">
	{#each groups as group, i (group.name)}
		<section aria-labelledby="group-{i}">
			<h2 id="group-{i}" class="mb-4 text-lg font-semibold tracking-tight">{group.name}</h2>
			<ul class="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
				{#each group.features as { icon: Icon, name, about, to, isUsed, needsLight } (name)}
					<li
						class={[
							'relative flex items-start gap-4 panel p-5',
							to && 'focus-within:border-ring hover:border-ring'
						]}
					>
						<span class="grid size-10 shrink-0 place-content-center rounded-lg bg-secondary">
							<Icon class="size-5" aria-hidden="true" />
						</span>
						<div class="min-w-0 flex-1 text-sm">
							<h3 class="text-base font-medium">
								{#if to}
									<!-- The link covers the card; the one for a device lies above it. -->
									<a href={href(to)} class="outline-none after:absolute after:inset-0">{name}</a>
								{:else}
									{name}
								{/if}
							</h3>
							<p class="text-muted-foreground">{about}</p>
							{#if isUsed}
								<p class="mt-2 flex items-center gap-1.5 text-primary-strong">
									<CheckIcon class="size-4" aria-hidden="true" />{m.explore_page_used()}
								</p>
							{/if}
							{#if needsLight}
								<p class="mt-2">
									{m.explore_page_needs_light()}
									<a href={href({ name: 'add-device' })} class="relative text-link">
										{m.page_add_device()}
									</a>
								</p>
							{/if}
						</div>
					</li>
				{/each}
			</ul>
		</section>
	{/each}
</div>

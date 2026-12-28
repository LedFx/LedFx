<script lang="ts">
	import PageSection from '$lib/components/page-section.svelte';
	import { m } from '$lib/paraglide/messages.js';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import type { Swatch, SwatchKind } from '$lib/api/types';
	import EmptyState from '$lib/components/empty-state.svelte';
	import NewSwatch from '$lib/components/new-swatch.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import { backgroundOf } from '$lib/components/schema-form/palette';
	import SwatchCard from '$lib/components/swatch-card.svelte';
	import { Button } from '$lib/components/ui/button';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { keptOrder } from '$lib/text';

	const ledfx = useLedFx();

	const KINDS: {
		kind: SwatchKind;
		yours: () => string;
		make: () => string;
		none: () => string;
		about: () => string;
		ledfxs: () => string;
	}[] = [
		{
			kind: 'colors',
			yours: m.colors_page_your_colors,
			make: m.shared_new_color,
			none: m.colors_page_no_colors,
			about: m.colors_page_about_color,
			ledfxs: m.colors_page_ledfx_colors
		},
		{
			kind: 'gradients',
			yours: m.colors_page_your_gradients,
			make: m.shared_new_gradient,
			none: m.colors_page_no_gradients,
			about: m.colors_page_about_gradient,
			ledfxs: m.colors_page_ledfx_gradients
		}
	];
	const of = (kind: SwatchKind, builtin: boolean) =>
		ledfx.palette[kind].filter((swatch) => swatch.builtin === builtin);

	const inOrder = { colors: keptOrder<Swatch>(), gradients: keptOrder<Swatch>() };

	let making = $state(false);
	let kindToMake = $state<SwatchKind>('colors');
	/** The look to begin with. */
	let start = $state<string>();
	function make(kind: SwatchKind, from?: string) {
		kindToMake = kind;
		start = from;
		making = true;
	}
</script>

<PageHeader
	back={{ to: href({ name: 'lights' }), label: m.page_lights() }}
	title={m.page_colors()}
	summary={m.colors_page_about()}
/>

<div class="grid gap-10">
	{#each KINDS as { kind, yours, make: newLabel, none, about, ledfxs } (kind)}
		{const own = $derived(inOrder[kind](of(kind, false)))}
		<PageSection title={yours()}>
			{#snippet actions()}
				<Button variant="outline" size="lg" onclick={() => make(kind)}>
					<PlusIcon />{newLabel()}
				</Button>
			{/snippet}
			{#if own.length > 0}
				<ul class="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4">
					{#each own as swatch (swatch.id)}
						<li><SwatchCard {kind} {swatch} /></li>
					{/each}
				</ul>
			{:else}
				<EmptyState title={none()}>
					{about()}
				</EmptyState>
			{/if}
		</PageSection>
		<PageSection title={ledfxs()} about={m.colors_page_ledfx_about()}>
			<ul class="grid grid-cols-[repeat(auto-fill,minmax(8rem,1fr))] gap-3">
				{#each of(kind, true) as swatch (swatch.id)}
					<li>
						<button
							type="button"
							class="block w-full overflow-hidden rounded-lg border bg-card text-left hover:border-input"
							onclick={() => make(kind, swatch.css)}
						>
							<span class="block h-10" style:background={backgroundOf(swatch.css)}></span>
							<span class="block truncate border-t px-2.5 py-1.5 text-sm" title={swatch.label}>
								{swatch.label}
							</span>
						</button>
					</li>
				{/each}
			</ul>
		</PageSection>
	{/each}
</div>

<NewSwatch bind:open={making} kind={kindToMake} {start} />

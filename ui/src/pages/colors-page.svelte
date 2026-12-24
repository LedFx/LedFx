<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import type { SwatchKind } from '$lib/api/types';
	import EmptyState from '$lib/components/empty-state.svelte';
	import NewSwatch from '$lib/components/new-swatch.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import { backgroundOf } from '$lib/components/schema-form/palette';
	import SwatchCard from '$lib/components/swatch-card.svelte';
	import { Button } from '$lib/components/ui/button';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { byName } from '$lib/text';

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
			yours: m.colors_page_your_colours,
			make: m.shared_new_colour,
			none: m.colors_page_no_colours,
			about: m.colors_page_about_colour,
			ledfxs: m.colors_page_ledfx_colours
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
		{const own = $derived(of(kind, false).toSorted(byName))}
		<section aria-labelledby="own-{kind}">
			<div class="mb-4 flex flex-wrap items-center justify-between gap-2">
				<h2 id="own-{kind}" class="text-lg font-semibold tracking-tight">{yours()}</h2>
				<Button variant="outline" size="lg" onclick={() => make(kind)}>
					<PlusIcon />{newLabel()}
				</Button>
			</div>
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
		</section>
		<section aria-labelledby="ledfx-{kind}">
			<h2 id="ledfx-{kind}" class="text-lg font-semibold tracking-tight">{ledfxs()}</h2>
			<p class="mb-4 text-sm text-muted-foreground">{m.colors_page_ledfx_about()}</p>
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
		</section>
	{/each}
</div>

<NewSwatch bind:open={making} kind={kindToMake} {start} />

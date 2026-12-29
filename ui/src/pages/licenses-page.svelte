<script lang="ts">
	import type { Licenses } from '$lib/api/v2/licenses';
	import ErrorText from '$lib/components/error-text.svelte';
	import LicenseRow from '$lib/components/license-row.svelte';
	import NoMatch from '$lib/components/no-match.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import PageSection from '$lib/components/page-section.svelte';
	import SearchField from '$lib/components/search-field.svelte';
	import { Skeleton } from '$lib/components/ui/skeleton';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { connection } from '$lib/state/connection.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { Reading } from '$lib/state/reading.svelte';
	import { isFound } from '$lib/text';

	const ledfx = useLedFx();
	let licenses = $state.raw<Licenses>();
	const reading = new Reading(async () => {
		licenses = await ledfx.api.licenses();
	});
	$effect(() => {
		void connection.times; // what LedFx didn't answer goes again
		if (!licenses) void reading.read();
	});

	let search = $state('');
	let field = $state<SearchField>();
	const parts = $derived.by(() => {
		const found = (of: Licenses[keyof Licenses]) =>
			of.filter(({ name, license }) => isFound(search, name, license ?? ''));
		return [
			{
				title: m.licenses_page_ledfx(),
				about: m.licenses_page_ledfx_about(),
				found: found(licenses?.ofLedFx ?? [])
			},
			{
				title: m.licenses_page_page(),
				about: m.licenses_page_page_about(),
				found: found(licenses?.ofPage ?? [])
			}
		].filter(({ found }) => found.length > 0);
	});
	const count = $derived(licenses && licenses.ofLedFx.length + licenses.ofPage.length);
</script>

<PageHeader
	back={{ to: href({ name: 'about' }), label: m.page_about() }}
	title={m.page_licenses()}
	summary={m.licenses_page_summary()}
/>

<div class="grid max-w-4xl grid-cols-1 gap-6">
	<SearchField
		bind:this={field}
		bind:value={search}
		label={m.licenses_page_search()}
		placeholder={count ? m.licenses_page_search_all({ count }) : m.licenses_page_search()}
		class="max-w-sm"
	/>
	{#each parts as { title, about, found } (title)}
		<PageSection {title} {about}>
			<ul class="divide-y overflow-hidden panel">
				{#each found as license (`${license.name} ${license.version}`)}
					<li><LicenseRow {license} /></li>
				{/each}
			</ul>
		</PageSection>
	{:else}
		{#if licenses}
			<NoMatch
				text={m.licenses_page_no_match({ search })}
				showAll={() => {
					search = '';
					field?.focus();
				}}
			/>
		{:else if reading.problem}
			<ErrorText message={reading.problem} />
		{:else}
			<Skeleton class="h-96" />
			<span class="sr-only">{m.shared_loading()}</span>
		{/if}
	{/each}
</div>

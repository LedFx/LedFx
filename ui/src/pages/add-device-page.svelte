<script lang="ts">
	import type { Settings } from '$lib/api/types';
	import AddHub from '$lib/components/add-hub.svelte';
	import FoundList from '$lib/components/found-list.svelte';
	import NoMatch from '$lib/components/no-match.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import SearchField from '$lib/components/search-field.svelte';
	import SettingsForm from '$lib/components/settings-form.svelte';
	import TypeList from '$lib/components/type-list.svelte';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo, href, router } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { isFound } from '$lib/text';
	import NotFoundPage from './not-found-page.svelte';

	/** The type in the address. Without one, the page asks for it. */
	let { type: chosen }: { type?: string } = $props();
	const ledfx = useLedFx();
	const type = $derived(ledfx.deviceTypes.find(({ id }) => id === chosen));

	/** The bridge or server comes first. Its page then has its devices. */
	const hubType = $derived(type?.hubType ? ledfx.hubType(type.hubType) : undefined);

	let search = $state('');
	let field = $state<SearchField>();
	function showAll() {
		search = '';
		field?.focus();
	}
	const found = $derived(ledfx.deviceTypes.filter(({ id, name }) => isFound(search, name, id)));

	async function add(config: Settings) {
		const from = router.current;
		const { id, light } = await ledfx.api.addDevice(type!.id, config);
		goTo(light ? { name: 'light', id: light } : { name: 'device', id }, { replace: true, from });
	}
</script>

{#if chosen === undefined}
	<PageHeader
		back={{ to: href({ name: 'devices' }), label: m.page_devices() }}
		title={m.page_add_device()}
	/>
	<div class="grid max-w-xl grid-cols-1 gap-8">
		<FoundList />
		<TypeList types={found} to={(id) => href({ name: 'add-device', type: id })}>
			{#snippet none()}
				<NoMatch text={m.add_device_no_type({ search })} {showAll} />
			{/snippet}
			<SearchField
				bind:this={field}
				bind:value={search}
				label={m.add_device_search_label()}
				placeholder={m.add_device_search({ count: ledfx.deviceTypes.length })}
				class="mb-3"
			/>
		</TypeList>
	</div>
{:else if type}
	<PageHeader
		back={{ to: href({ name: 'add-device' }), label: m.page_add_device() }}
		title={m.action_add_name({ name: hubType?.name ?? type.name })}
		summary={hubType ? m.add_hub_opens_page() : m.add_device_opens_light()}
	/>
	<div class="grid max-w-xl grid-cols-1 gap-8">
		{#if hubType}
			<AddHub type={hubType} />
		{:else}
			<SettingsForm
				label={m.shared_device_settings()}
				action={m.action_add()}
				fields={ledfx.fieldsOf(type)}
				save={add}
			/>
		{/if}
	</div>
{:else}
	<NotFoundPage />
{/if}

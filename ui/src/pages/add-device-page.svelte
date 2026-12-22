<script lang="ts">
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import type { Settings } from '$lib/api/types';
	import FindDevices from '$lib/components/find-devices.svelte';
	import FoundList from '$lib/components/found-list.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import SearchField from '$lib/components/search-field.svelte';
	import SettingsForm from '$lib/components/settings-form.svelte';
	import TypeList from '$lib/components/type-list.svelte';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo, href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { byName, isFound } from '$lib/text';
	import NotFoundPage from './not-found-page.svelte';

	/** The type in the address. Without one, the page asks for it. */
	let { type: chosen }: { type?: string } = $props();
	const ledfx = useLedFx();
	const type = $derived(ledfx.deviceTypes.find(({ id }) => id === chosen));

	/** Their search takes something, so it is on their own page. */
	const searches = $derived(ledfx.deviceTypes.filter((each) => each.discoverable && each.search));

	/** Where LedFx found the only bridge of this type. The form starts with it. */
	const start = $derived.by((): Settings => {
		const bridges = ledfx.offers.filter(
			(offer) => offer.type === chosen && offer.nextStep === 'pair'
		);
		const [bridge] = bridges.length === 1 ? bridges : [];
		return bridge?.address ? { ip_address: bridge.address } : {};
	});
	const fields = $derived(
		ledfx
			.fieldsOf(type)
			.map((field) => (field.key in start ? { ...field, default: start[field.key] } : field))
	);

	let search = $state('');
	const found = $derived(
		ledfx.deviceTypes.filter(({ id, name }) => isFound(search, name, id)).toSorted(byName)
	);

	async function add(config: Settings) {
		const { id, light } = await ledfx.api.addDevice(type!.id, { ...start, ...config });
		goTo(light ? { name: 'light', id: light } : { name: 'device', id }, { replace: true });
	}
</script>

{#if chosen === undefined}
	<PageHeader
		back={{ to: href({ name: 'devices' }), label: m.page_devices() }}
		title={m.page_add_device()}
	/>
	<div class="grid max-w-xl grid-cols-1 gap-8">
		<div class="grid min-w-0 gap-3">
			<FoundList />
			{#each searches as { id, name } (id)}
				<p class="text-sm text-muted-foreground">
					<ParaglideMessage message={m.find_devices_own} inputs={{ name }}>
						{#snippet link({ children })}
							<a href={href({ name: 'add-device', type: id })} class="text-link">
								{@render children?.()}
							</a>
						{/snippet}
					</ParaglideMessage>
				</p>
			{/each}
		</div>
		<TypeList
			types={found}
			to={(id) => href({ name: 'add-device', type: id })}
			none={m.add_device_no_type({ search })}
		>
			<SearchField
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
		title={m.action_add_name({ name: type.name })}
		summary={m.add_device_opens_light()}
	/>
	<div class="grid max-w-xl grid-cols-1 gap-8">
		{#if searches.includes(type)}<FindDevices {type} />{/if}
		<div>
			{#if searches.includes(type)}<h2 class="mb-3 font-medium">{m.add_device_or_type()}</h2>{/if}
			<SettingsForm
				label={m.shared_device_settings()}
				action={m.add_device_add()}
				{fields}
				save={add}
			/>
		</div>
	</div>
{:else}
	<NotFoundPage />
{/if}

<script lang="ts">
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
	import type { Settings } from '$lib/api/types';
	import FindDevices from '$lib/components/find-devices.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import SearchField from '$lib/components/search-field.svelte';
	import SettingsForm from '$lib/components/settings-form.svelte';
	import { searchable } from '$lib/device-searches';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo, href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { byName, isFound } from '$lib/text';
	import NotFoundPage from './not-found-page.svelte';

	/** The type in the address. Without one, the page asks for it. */
	let { type: chosen }: { type?: string } = $props();
	const ledfx = useLedFx();
	const type = $derived(ledfx.deviceTypes.find(({ id }) => id === chosen));

	/** It asks a server, so its page searches too. */
	const server = $derived(
		searchable(ledfx.deviceTypes).find((each) => each.server && each.id === chosen)
	);

	let search = $state('');
	const found = $derived(
		ledfx.deviceTypes.filter(({ id, name }) => isFound(search, name, id)).toSorted(byName)
	);

	async function add(config: Settings) {
		const { id, light } = await ledfx.api.addDevice(type!.id, config);
		goTo(light ? { name: 'light', id: light } : { name: 'device', id }, { replace: true });
	}
</script>

{#if chosen === undefined}
	<PageHeader
		back={{ to: href({ name: 'devices' }), label: m.page_devices() }}
		title={m.page_add_device()}
	/>
	<div class="grid max-w-xl grid-cols-1 gap-8">
		<FindDevices />
		<section aria-labelledby="types">
			<h2 id="types" class="mb-3 font-medium">{m.shared_choose_type()}</h2>
			<SearchField
				bind:value={search}
				label={m.add_device_search_label()}
				placeholder={m.add_device_search({ count: ledfx.deviceTypes.length })}
				class="mb-3"
			/>
			<ul class="divide-y overflow-hidden panel">
				{#each found as { id, name } (id)}
					<li>
						<a
							href={href({ name: 'add-device', type: id })}
							class="flex min-h-11 items-center justify-between gap-4 px-4 py-2 text-sm font-medium hover:bg-accent focus-visible:bg-accent"
						>
							{name}
							<ChevronRightIcon class="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
						</a>
					</li>
				{:else}
					<li class="p-4 text-sm text-muted-foreground">{m.add_device_no_type({ search })}</li>
				{/each}
			</ul>
		</section>
	</div>
{:else if type}
	<PageHeader
		back={{ to: href({ name: 'add-device' }), label: m.page_add_device() }}
		title={m.action_add_name({ name: type.name })}
		summary={m.add_device_opens_light()}
	/>
	<div class="grid max-w-xl grid-cols-1 gap-8">
		{#if server}<FindDevices {server} />{/if}
		<div>
			{#if server}<h2 class="mb-3 font-medium">{m.add_device_or_type()}</h2>{/if}
			<SettingsForm
				label={m.shared_device_settings()}
				action={m.add_device_add()}
				fields={ledfx.fieldsOf(type)}
				save={add}
			/>
		</div>
	</div>
{:else}
	<NotFoundPage />
{/if}

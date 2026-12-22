<script lang="ts">
	import PlusIcon from '@lucide/svelte/icons/plus';
	import type { Device } from '$lib/api/types';
	import DeviceStatus from '$lib/components/device-status.svelte';
	import EmptyState from '$lib/components/empty-state.svelte';
	import FoundList from '$lib/components/found-list.svelte';
	import LightChip from '$lib/components/light-chip.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { byName } from '$lib/text';

	const ledfx = useLedFx();
	const devices = $derived(ledfx.devices.toSorted(byName));
	const factsOf = ({ type, pixels, address }: Device) =>
		[
			ledfx.deviceType(type)?.name ?? type,
			address,
			pixels > 0 && m.shared_pixels({ count: pixels })
		].filter(Boolean);
</script>

<PageHeader title={m.page_devices()} summary={m.devices_page_summary()}>
	<Button size="lg" href={href({ name: 'add-device' })}><PlusIcon />{m.page_add_device()}</Button>
</PageHeader>

<FoundList onlyOffers class="mb-6 max-w-xl" />

{#if devices.length > 0}
	<ul class="divide-y overflow-hidden panel">
		{#each devices as device (device.id)}
			<li
				class="relative grid gap-x-6 gap-y-2 p-4 focus-within:bg-accent/40 hover:bg-accent/40 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_6rem] sm:items-center"
			>
				<div class="min-w-0">
					<h2 class="truncate font-medium">
						<!-- The link covers the row; the lights lie above it. -->
						<a
							href={href({ name: 'device', id: device.id })}
							class="outline-none after:absolute after:inset-0"
						>
							{device.name}
						</a>
					</h2>
					<p class="truncate text-sm text-muted-foreground">{factsOf(device).join(' · ')}</p>
				</div>
				<ul class="flex flex-wrap gap-1.5" aria-label={m.shared_lights_on({ name: device.name })}>
					{#each ledfx.lightsOn(device) as light (light.id)}
						<li class="max-w-full"><LightChip {light} /></li>
					{:else}
						<li class="text-sm text-muted-foreground">{m.devices_page_unused()}</li>
					{/each}
				</ul>
				<DeviceStatus {device} />
			</li>
		{/each}
	</ul>
{:else}
	<EmptyState title={m.devices_page_empty()}>{m.devices_page_empty_about()}</EmptyState>
{/if}

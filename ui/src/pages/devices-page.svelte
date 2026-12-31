<script lang="ts">
	import { untrack } from 'svelte';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import type { Device, Hub, HubId } from '$lib/api/types';
	import DeviceStatus from '$lib/components/device-status.svelte';
	import EmptyState from '$lib/components/empty-state.svelte';
	import FoundList from '$lib/components/found-list.svelte';
	import HubStatus from '$lib/components/hub-status.svelte';
	import LightChip from '$lib/components/light-chip.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import PairDialog from '$lib/components/pair-dialog.svelte';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { keptOrder } from '$lib/text';

	const ledfx = useLedFx();
	let pairing = $state<PairDialog>();
	const pairAgain = (id: HubId) => attempt(m.hub_pair_failed(), () => pairing!.pair(id));
	const [devicesInOrder, hubsInOrder] = [keptOrder<Device>(), keptOrder<Hub>()];
	const devices = $derived(devicesInOrder(ledfx.devices));
	const hubs = $derived(hubsInOrder(ledfx.hubs));
	/** Nothing was here when the page opened: then it has the room for all that LedFx finds meanwhile. */
	const wasEmpty = untrack(() => ledfx.devices.length === 0 && ledfx.hubs.length === 0);
	/** LedFx reaches them by itself. */
	const others = $derived(devices.filter((device) => !device.hub || !ledfx.hub(device.hub)));
	const factsOf = ({ type, pixels, address, hub }: Device) =>
		[
			ledfx.deviceType(type)?.name ?? type,
			!hub && address,
			pixels > 0 && m.shared_pixels({ count: pixels })
		].filter(Boolean);
</script>

<PageHeader title={m.page_devices()} summary={m.devices_page_summary()}>
	<Button size="lg" href={href({ name: 'add-device' })}><PlusIcon />{m.page_add_device()}</Button>
</PageHeader>

<FoundList onlyOffers={!wasEmpty} class="mb-6 max-w-xl" />

{#snippet row(device: Device, heading: 'h2' | 'h3')}
	<li
		class="relative grid gap-x-6 gap-y-2 p-4 focus-within:bg-accent/40 hover:bg-accent/40 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_9rem] sm:items-center"
	>
		<div class="min-w-0">
			<svelte:element this={heading} class="truncate font-medium">
				<!-- The link covers the row; the lights lie above it. -->
				<a
					href={href({ name: 'device', id: device.id })}
					class="outline-none after:absolute after:inset-0"
				>
					{device.name}
				</a>
			</svelte:element>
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
{/snippet}

{#each hubs as hub (hub.id)}
	{const behind = $derived(devices.filter((device) => device.hub === hub.id))}
	<section aria-labelledby="hub-{hub.id}" class="mb-6 overflow-hidden panel">
		<div
			class="relative flex flex-wrap items-center gap-x-6 gap-y-2 p-4 focus-within:bg-accent/40 hover:bg-accent/40"
		>
			<div class="min-w-40 flex-1">
				<h2 id="hub-{hub.id}" class="truncate font-medium">
					<!-- The link covers the bridge's own row, as a device's does; the button lies above it. -->
					<a
						href={href({ name: 'hub', id: hub.id })}
						class="outline-none after:absolute after:inset-0"
					>
						{hub.name}
					</a>
				</h2>
				<p class="truncate text-sm text-muted-foreground">
					{[ledfx.hubType(hub.type)?.name, hub.address].filter(Boolean).join(' · ')}
				</p>
			</div>
			<HubStatus {hub} />
			{#if hub.address && hub.needsPairing}
				<Button variant="outline" class="relative" onclick={() => pairAgain(hub.id)}>
					{m.hub_pair_again()}
				</Button>
			{:else}
				<Button variant="outline" class="relative" href={href({ name: 'hub', id: hub.id })}>
					{hub.address ? m.devices_page_choose() : m.hub_enter_address()}
				</Button>
			{/if}
		</div>
		{#if behind.length > 0}
			<ul class="divide-y border-t sm:pl-4">
				{#each behind as device (device.id)}{@render row(device, 'h3')}{/each}
			</ul>
		{/if}
	</section>
{/each}
{#if others.length > 0}
	<ul class="divide-y overflow-hidden panel">
		{#each others as device (device.id)}{@render row(device, 'h2')}{/each}
	</ul>
{:else if hubs.length === 0}
	<EmptyState title={m.devices_page_empty()}>{m.devices_page_empty_about()}</EmptyState>
{/if}
<PairDialog bind:this={pairing} />

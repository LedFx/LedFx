<script lang="ts">
	import type { DeviceId, Settings } from '$lib/api/types';
	import DeviceIntegrations from '$lib/components/device-integrations.svelte';
	import DeviceStatus from '$lib/components/device-status.svelte';
	import HubStatus from '$lib/components/hub-status.svelte';
	import LightChip from '$lib/components/light-chip.svelte';
	import NotUsable from '$lib/components/not-usable.svelte';
	import TroubleBox from '$lib/components/trouble-box.svelte';
	import TroubleText from '$lib/components/trouble-text.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import MoreMenu from '$lib/components/more-menu.svelte';
	import RemoveDevice from '$lib/components/remove-device.svelte';
	import SettingsForm from '$lib/components/settings-form.svelte';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import NotFoundPage from './not-found-page.svelte';

	let { id }: { id: DeviceId } = $props();
	const ledfx = useLedFx();

	const device = $derived(ledfx.device(id));
	const type = $derived(device && ledfx.deviceType(device.type));
	const hub = $derived(device?.hub ? ledfx.hub(device.hub) : undefined);

	let removing = $state(false);
	const save = (changes: Settings) => ledfx.api.updateDevice(id, changes);
</script>

{#if device}
	<PageHeader
		back={{ to: href({ name: 'devices' }), label: m.page_devices() }}
		title={device.name}
		summary={type?.name ?? device.type}
	>
		<DeviceStatus {device} />
		<MoreMenu name={device.name} remove={() => (removing = true)} />
	</PageHeader>
	<RemoveDevice bind:open={removing} {device} />
	{#if device.isLoaded && !device.online && device.trouble}
		<TroubleBox class="mb-6 max-w-xl">
			<TroubleText trouble={device.trouble} />
			{#if !hub}<span class="text-muted-foreground">{m.device_tries_again()}</span>{/if}
		</TroubleBox>
	{:else if device.isSilent}
		<p class="mb-6 max-w-xl text-sm text-muted-foreground">{m.device_silent_about()}</p>
	{/if}

	<div class="grid max-w-xl grid-cols-1 gap-6">
		<section aria-label={m.shared_lights_on({ name: device.name })}>
			<h2 class="mb-3 font-medium">{m.device_lights_heading()}</h2>
			<ul class="flex flex-wrap gap-1.5">
				{#each ledfx.lightsOn(device) as light (light.id)}
					<li class="max-w-full"><LightChip {light} /></li>
				{:else}
					<li class="text-sm">{m.device_no_lights()}</li>
				{/each}
			</ul>
		</section>
		{#if hub}
			<!-- It has the address, and the login. -->
			<section aria-labelledby="hub">
				<h2 id="hub" class="mb-3 font-medium">
					{ledfx.hubType(hub.type)?.name}
				</h2>
				<div class="flex items-center gap-4 text-sm">
					<a href={href({ name: 'hub', id: hub.id })} class="text-link">{hub.name}</a>
					<HubStatus {hub} />
				</div>
			</section>
		{/if}
		<DeviceIntegrations {device} />
		{#if type && device.isLoaded}
			<section aria-labelledby="settings">
				<h2 id="settings" class="mb-3 font-medium">{m.shared_device_settings()}</h2>
				<SettingsForm
					label={m.shared_device_settings()}
					fields={ledfx.fieldsOf(type)}
					config={device.config}
					secrets={device.secrets}
					{save}
				/>
			</section>
		{:else}
			<NotUsable what="device" type={device.type} isKnown={type !== undefined} />
		{/if}
	</div>
{:else}
	<NotFoundPage />
{/if}

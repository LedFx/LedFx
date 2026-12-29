<script lang="ts">
	import PageSection from '$lib/components/page-section.svelte';
	import type { DeviceId, Settings } from '$lib/api/types';
	import ByItself from '$lib/components/by-itself.svelte';
	import DeviceIntegrations from '$lib/components/device-integrations.svelte';
	import DeviceMap from '$lib/components/device-map.svelte';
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
	import { lengthOf } from '$lib/layout/layout';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import NotFoundPage from './not-found-page.svelte';

	let { id }: { id: DeviceId } = $props();
	const ledfx = useLedFx();

	const device = $derived(ledfx.device(id));
	const type = $derived(device && ledfx.deviceType(device.type));
	const hub = $derived(device?.hub ? ledfx.hub(device.hub) : undefined);

	const trouble = $derived(device?.isLoaded && !device.online ? device.trouble : undefined);

	/** What the light says that it can show can be less than what is set. */
	const rateNote = $derived(
		device?.frameRate !== undefined && device.frameRate < Number(device.config.refresh_rate)
			? m.device_frame_rate({ count: device.frameRate })
			: undefined
	);

	/** A light has only a part of it, so no light's own preview shows the whole. */
	const isShared = $derived(
		!!device &&
			ledfx.lightsOn(device).some(({ segments }) => {
				const own = segments.filter(({ device_id }) => device_id === device.id);
				return own.reduce((sum, each) => sum + lengthOf(each), 0) < device.pixels;
			})
	);

	let removing = $state(false);
	const save = (changes: Settings) => ledfx.api.updateDevice(id, changes);
</script>

{#if device}
	<PageHeader
		back={{ to: href({ name: 'devices' }), label: m.page_devices() }}
		title={device.name}
		summary={type?.name ?? device.type}
	>
		{#snippet status()}<DeviceStatus {device} />{/snippet}
		<MoreMenu name={device.name} remove={() => (removing = true)} />
	</PageHeader>
	<RemoveDevice bind:open={removing} {device} />
	<ByItself when={!!trouble} says={trouble?.reason} isBad>
		<TroubleBox class="mb-6 max-w-xl">
			<TroubleText trouble={trouble!} />
			{#if !hub}<span class="text-muted-foreground">{m.device_tries_again()}</span>{/if}
		</TroubleBox>
	</ByItself>
	<ByItself when={!trouble && device.isSilent} says={m.device_silent_about()}>
		<p class="mb-6 max-w-xl text-sm text-muted-foreground">{m.device_silent_about()}</p>
	</ByItself>

	<div class="grid max-w-xl grid-cols-1 gap-6">
		{#if isShared}
			<DeviceMap {device} />
		{:else}
			<PageSection
				title={m.device_lights_heading()}
				aria-label={m.shared_lights_on({ name: device.name })}
			>
				<ul class="flex flex-wrap gap-1.5">
					{#each ledfx.lightsOn(device) as light (light.id)}
						<li class="max-w-full"><LightChip {light} /></li>
					{:else}
						<li class="text-sm">{m.device_no_lights()}</li>
					{/each}
				</ul>
			</PageSection>
		{/if}
		{#if hub}
			<!-- It has the address, and the login. -->
			<PageSection title={ledfx.hubType(hub.type)?.name ?? ''}>
				<div class="flex items-center gap-4 text-sm">
					<a href={href({ name: 'hub', id: hub.id })} class="text-link">{hub.name}</a>
					<HubStatus {hub} />
				</div>
			</PageSection>
		{/if}
		<DeviceIntegrations {device} />
		{#if type && device.isLoaded}
			<PageSection title={m.shared_device_settings()}>
				<SettingsForm
					label={m.shared_device_settings()}
					fields={ledfx.fieldsOf(type)}
					config={device.config}
					secrets={device.secrets}
					notes={{ refresh_rate: rateNote }}
					{save}
				/>
			</PageSection>
		{:else}
			<NotUsable what="device" type={device.type} isKnown={type !== undefined} />
		{/if}
	</div>
{:else}
	<NotFoundPage />
{/if}

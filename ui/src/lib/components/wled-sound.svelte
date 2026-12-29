<!-- Which WLEDs get the sound that LedFx hears. -->
<script lang="ts">
	import type { Device, DeviceId, Integration } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { Draft } from '$lib/state/draft.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { keptOrder } from '$lib/text';
	import { wledsOf } from '$lib/wled-sound';
	import ErrorText from './error-text.svelte';
	import FoundList from './found-list.svelte';
	import SchemaForm from './schema-form/schema-form.svelte';
	import WledWithSound from './wled-with-sound.svelte';

	let { of: integration }: { of: Integration } = $props();
	const ledfx = useLedFx();

	const draft = new Draft((changes) => ledfx.api.updateIntegration(integration.id, changes));
	const values = $derived(draft.over(integration.config));
	const chosen = $derived(values.device_ids as DeviceId[]);
	const sendTo = $derived(
		ledfx.fieldsOf(ledfx.integrationType(integration.type)).filter(({ key }) => key === 'send_to')
	);
	const { types, devices } = $derived(wledsOf(ledfx, integration.type));
	const inOrder = keptOrder<Device>();

	const choose = (id: DeviceId, isChosen: boolean) =>
		draft.set('device_ids', isChosen ? [...chosen, id] : chosen.filter((each) => each !== id));
</script>

<div class="grid gap-4">
	<div class="panel">
		<div class="p-4 md:px-5">
			<SchemaForm
				fields={sendTo}
				{values}
				errors={draft.errors}
				past={draft.past}
				onchange={(key, value) => draft.set(key, value)}
			/>
			{#if values.send_to === 'all'}
				<p class="mt-2 text-sm text-muted-foreground">{m.wled_sound_all()}</p>
			{/if}
		</div>
		{#if values.send_to === 'chosen'}
			<ul class="divide-y border-t">
				{#each inOrder(devices) as device (device.id)}
					<WledWithSound
						{device}
						from={integration.id}
						isChosen={chosen.includes(device.id)}
						onchoose={(isChosen) => choose(device.id, isChosen)}
						sound={integration.wleds?.find(({ id }) => id === device.id)}
					/>
				{:else}
					<li class="p-4 text-sm text-muted-foreground md:px-5">{m.wled_sound_none()}</li>
				{/each}
			</ul>
			<ErrorText
				message={draft.errors.device_ids}
				over={draft.past.device_ids}
				class="px-4 pb-4 md:px-5"
			/>
		{/if}
	</div>
	{#if values.send_to === 'chosen'}
		{#each types as type (type)}
			<FoundList {type} onlyOffers onadded={(id) => choose(id, true)} />
		{/each}
		<p class="text-sm">
			<a href={href({ name: 'add-device' })} class="text-link">{m.wled_sound_missing()}</a>
		</p>
	{/if}
</div>

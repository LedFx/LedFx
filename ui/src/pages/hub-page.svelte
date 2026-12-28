<!-- A bridge or a server: whether LedFx can use it, what is behind it, and its settings. -->
<script lang="ts">
	import PageSection from '$lib/components/page-section.svelte';
	import type { HubId, Settings } from '$lib/api/types';
	import BehindHub from '$lib/components/behind-hub.svelte';
	import ByItself from '$lib/components/by-itself.svelte';
	import HubStatus from '$lib/components/hub-status.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import PairDialog from '$lib/components/pair-dialog.svelte';
	import RemovalList from '$lib/components/removal-list.svelte';
	import MoreMenu from '$lib/components/more-menu.svelte';
	import RemoveDialog from '$lib/components/remove-dialog.svelte';
	import SettingsForm from '$lib/components/settings-form.svelte';
	import TroubleBox from '$lib/components/trouble-box.svelte';
	import TroubleText from '$lib/components/trouble-text.svelte';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { removalSentences } from '$lib/removal';
	import { href } from '$lib/router.svelte';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import NotFoundPage from './not-found-page.svelte';

	let { id }: { id: HubId } = $props();
	const ledfx = useLedFx();
	const hub = $derived(ledfx.hub(id));
	const type = $derived(hub && ledfx.hubType(hub.type));

	const trouble = $derived(hub?.address ? hub.trouble : undefined);

	let pairing = $state<PairDialog>();
	const pairAgain = () => attempt(m.hub_pair_failed(), () => pairing!.pair(id));
	const save = (changes: Settings) => ledfx.api.updateHub(id, changes);
	let removing = $state(false);
</script>

{#if hub}
	<PageHeader
		back={{ to: href({ name: 'devices' }), label: m.page_devices() }}
		title={hub.name}
		summary={type?.name}
	>
		{#snippet status()}<HubStatus {hub} />{/snippet}
		<MoreMenu name={hub.name} remove={() => (removing = true)} />
	</PageHeader>
	<RemoveDialog
		bind:open={removing}
		name={hub.name}
		description={m.hub_remove_about()}
		remove={() => ledfx.api.removeHub(id)}
		next={{ name: 'devices' }}
	>
		<RemovalList
			sentences={ledfx.api
				.hubRemoval(id)
				.then((removal) => removalSentences(removal, ledfx.nameOf))}
		/>
	</RemoveDialog>
	<div class="grid max-w-xl grid-cols-1 gap-6">
		{#if !hub.address}
			<TroubleBox>{m.hub_no_address()}</TroubleBox>
		{/if}
		<ByItself when={!!trouble} says={trouble?.reason} isBad>
			<TroubleBox class="flex flex-wrap items-center justify-between gap-4">
				<p class="min-w-48 flex-1">
					<TroubleText trouble={trouble!} />
					{#if !hub.needsPairing}
						<span class="text-muted-foreground">{m.hub_tries_again()}</span>
					{/if}
				</p>
				{#if hub.needsPairing}
					<Button size="lg" onclick={pairAgain}>{m.hub_pair_again()}</Button>
				{/if}
			</TroubleBox>
		</ByItself>
		{#if hub.online}<BehindHub {hub} />{/if}
		<PageSection title={m.shared_connection()}>
			<SettingsForm
				label={m.shared_connection()}
				fields={ledfx.fieldsOf(type).filter(({ key }) => type?.changeable.includes(key))}
				config={hub.config}
				{save}
			/>
		</PageSection>
	</div>
	<PairDialog bind:this={pairing} />
{:else}
	<NotFoundPage />
{/if}

<!-- A bridge or a server: whether LedFx can use it, what is behind it, and its settings. -->
<script lang="ts">
	import type { HubId, Settings } from '$lib/api/types';
	import BehindHub from '$lib/components/behind-hub.svelte';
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
		<HubStatus {hub} />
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
		{:else if hub.trouble}
			<TroubleBox class="flex flex-wrap items-center justify-between gap-4">
				<p class="min-w-48 flex-1">
					<TroubleText trouble={hub.trouble} />
					{#if !hub.needsPairing}
						<span class="text-muted-foreground">{m.hub_tries_again()}</span>
					{/if}
				</p>
				{#if hub.needsPairing}
					<Button size="lg" onclick={pairAgain}>{m.hub_pair_again()}</Button>
				{/if}
			</TroubleBox>
		{/if}
		{#if hub.online}<BehindHub {hub} />{/if}
		<section aria-labelledby="connection">
			<h2 id="connection" class="mb-3 font-medium">{m.shared_connection()}</h2>
			<SettingsForm
				label={m.shared_connection()}
				fields={ledfx.fieldsOf(type).filter(({ key }) => type?.changeable.includes(key))}
				config={hub.config}
				{save}
			/>
		</section>
	</div>
	<PairDialog bind:this={pairing} />
{:else}
	<NotFoundPage />
{/if}

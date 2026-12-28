<script lang="ts">
	import PageSection from '$lib/components/page-section.svelte';
	import type { Settings } from '$lib/api/types';
	import PageHeader from '$lib/components/page-header.svelte';
	import MoreMenu from '$lib/components/more-menu.svelte';
	import RemoveDialog from '$lib/components/remove-dialog.svelte';
	import SettingsForm from '$lib/components/settings-form.svelte';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import NotFoundPage from './not-found-page.svelte';

	let { id }: { id: string } = $props();
	const ledfx = useLedFx();
	const server = $derived(ledfx.soundServers.find((each) => each.key === id));
	/** One that is there says nothing about its server: LedFx connects when it listens. */
	const isThere = $derived(
		ledfx.audio.inputs.find((input) => input.id === server?.input)?.available
	);

	const save = (changes: Settings) => ledfx.api.updateSoundServer(server!, changes);
	let removing = $state(false);
</script>

{#if server}
	{const kind = $derived(ledfx.soundServerType(server.type))}
	<PageHeader
		back={{ to: href({ name: 'audio' }), label: m.page_audio() }}
		title={server.name}
		summary={kind?.name}
		trouble={isThere ? undefined : m.shared_not_there()}
	>
		<MoreMenu name={server.name} remove={() => (removing = true)} />
	</PageHeader>
	<RemoveDialog
		bind:open={removing}
		name={server.name}
		description={m.sound_server_remove_about()}
		remove={() => ledfx.api.removeSoundServer(server)}
		next={{ name: 'audio' }}
	/>
	<PageSection class="max-w-xl" title={m.shared_server_settings()}>
		<SettingsForm
			label={m.shared_server_settings()}
			fields={ledfx.fieldsOf(kind).filter(({ key }) => kind?.changeable.includes(key))}
			config={server.config}
			secrets={server.secrets}
			{save}
		/>
	</PageSection>
{:else}
	<NotFoundPage />
{/if}

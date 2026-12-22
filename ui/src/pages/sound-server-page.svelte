<script lang="ts">
	import type { Settings } from '$lib/api/types';
	import PageHeader from '$lib/components/page-header.svelte';
	import RemoveButton from '$lib/components/remove-button.svelte';
	import SettingsForm from '$lib/components/settings-form.svelte';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import NotFoundPage from './not-found-page.svelte';

	let { id }: { id: string } = $props();
	const ledfx = useLedFx();
	const server = $derived(ledfx.soundServers.find((each) => each.key === id));

	const save = (changes: Settings) => ledfx.api.updateSoundServer(server!, changes);
</script>

{#if server}
	{const kind = $derived(ledfx.soundServerType(server.type))}
	<PageHeader
		back={{ to: href({ name: 'audio' }), label: m.page_audio() }}
		title={server.name}
		summary={kind?.name}
	>
		<RemoveButton
			name={server.name}
			description={m.sound_server_remove_about()}
			remove={() => ledfx.api.removeSoundServer(server)}
			next={{ name: 'audio' }}
		/>
	</PageHeader>
	<div class="max-w-xl">
		<SettingsForm
			label={m.shared_server_settings()}
			fields={ledfx.fieldsOf(kind).filter(({ key }) => kind?.changeable.includes(key))}
			config={server.config}
			secrets={server.secrets}
			{save}
		/>
	</div>
{:else}
	<NotFoundPage />
{/if}

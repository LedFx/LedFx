<script lang="ts">
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
	import { onDestroy } from 'svelte';
	import type { FoundServer, Settings, SoundServerType } from '$lib/api/types';
	import FindPanel from '$lib/components/find-panel.svelte';
	import FoundRow from '$lib/components/found-row.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import SettingsForm from '$lib/components/settings-form.svelte';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo, href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import NotFoundPage from './not-found-page.svelte';

	/** The type in the address. Without one, the page asks for it. */
	let { type }: { type?: string } = $props();
	const ledfx = useLedFx();
	const kind = $derived(ledfx.soundServerType(type));
	let found = $state.raw<FoundServer[]>();
	const page = new AbortController();
	onDestroy(() => page.abort());

	/** Whoever adds one wants to hear it. */
	async function add(type: SoundServerType, config: Settings) {
		const added = await ledfx.api.addSoundServer(type, config);
		const system = ledfx.soundServerType(type)?.name;
		const input = ledfx.audio.inputs.find((each) => each.name === added && each.system === system);
		if (input) {
			await ledfx.api.chooseInput(input);
		}
		goTo({ name: 'audio' }, { replace: true });
	}
</script>

{#if type === undefined}
	<PageHeader
		back={{ to: href({ name: 'audio' }), label: m.page_audio() }}
		title={m.page_add_sound_server()}
		summary={m.add_sound_server_about()}
	/>
	<div class="grid max-w-xl grid-cols-1 gap-8">
		<FindPanel
			title={m.add_sound_server_find_title()}
			about={m.add_sound_server_find_about()}
			nothing={m.add_sound_server_find_nothing()}
			{found}
			keyOf={({ address }) => address}
			search={() => {
				found = [];
				return ledfx.api.findSoundServers((all) => (found = all), page.signal);
			}}
		>
			{#snippet row({ name, address, key })}
				<FoundRow
					{name}
					{address}
					to={key ? href({ name: 'sound-server', id: key }) : undefined}
					add={() => add('sendspin', { name, server_url: address })}
				/>
			{/snippet}
		</FindPanel>
		<section aria-labelledby="types">
			<h2 id="types" class="mb-3 font-medium">{m.shared_choose_type()}</h2>
			<ul class="divide-y overflow-hidden panel">
				{#each ledfx.soundServerTypes as { id, name, summary } (id)}
					<li>
						<a
							href={href({ name: 'add-sound-server', type: id })}
							class="flex items-center justify-between gap-4 px-4 py-3 text-sm hover:bg-accent focus-visible:bg-accent"
						>
							<span>
								<span class="block font-medium">{name}</span>
								<span class="block text-muted-foreground">{summary}</span>
							</span>
							<ChevronRightIcon class="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
						</a>
					</li>
				{/each}
			</ul>
		</section>
	</div>
{:else if kind}
	<PageHeader
		back={{ to: href({ name: 'add-sound-server' }), label: m.page_add_sound_server() }}
		title={m.action_add_name({ name: kind.name })}
		summary={kind.summary}
	/>
	<div class="max-w-xl">
		{#if kind.id === 'snapcast' && ledfx.system?.features.snapcast_flac === false}
			<p class="mb-6 text-sm text-muted-foreground">
				<ParaglideMessage message={m.add_sound_server_no_flac}>
					{#snippet code({ children })}<code>{@render children?.()}</code>{/snippet}
				</ParaglideMessage>
			</p>
		{/if}
		<SettingsForm
			label={m.shared_server_settings()}
			action={m.add_sound_server_add()}
			fields={ledfx.fieldsOf(kind)}
			save={(config) => add(kind.id, config)}
		/>
	</div>
{:else}
	<NotFoundPage />
{/if}

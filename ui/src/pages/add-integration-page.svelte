<script lang="ts">
	import PlugIcon from '@lucide/svelte/icons/plug';
	import type { Settings } from '$lib/api/types';
	import BrokerSearch from '$lib/components/broker-search.svelte';
	import IntegrationGuide from '$lib/components/integration-guide.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import SettingsForm from '$lib/components/settings-form.svelte';
	import TypeList from '$lib/components/type-list.svelte';
	import { formFields, GUIDES } from '$lib/integration-guides';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo, href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import NotFoundPage from './not-found-page.svelte';

	/** The type in the address. Without one, the page asks for it. */
	let { type: chosen }: { type?: string } = $props();
	const ledfx = useLedFx();
	const has = (type: string) => ledfx.integrations.filter((each) => each.type === type).length;
	const types = $derived(
		ledfx.integrationTypes
			.filter(({ canAdd }) => canAdd)
			.map((type) => ({
				...type,
				Icon: GUIDES[type.id]?.icon ?? PlugIcon,
				note: has(type.id) > 0 ? m.add_integration_page_have({ count: has(type.id) }) : undefined
			}))
	);
	const type = $derived(types.find(({ id }) => id === chosen));
	const guide = $derived(type && GUIDES[type.id]);

	let form = $state<SettingsForm>();

	async function add(config: Settings) {
		const id = await ledfx.api.addIntegration(type!.id, { ...guide?.start?.(ledfx), ...config });
		goTo({ name: 'integration', id }, { replace: true });
	}
</script>

{#if chosen === undefined}
	<PageHeader
		back={{ to: href({ name: 'settings' }), label: m.page_settings() }}
		title={m.page_add_integration()}
		summary={m.add_integration_page_summary()}
	/>
	<div class="max-w-xl">
		<TypeList {types} to={(id) => href({ name: 'add-integration', type: id })} />
	</div>
{:else if type}
	<PageHeader
		back={{ to: href({ name: 'add-integration' }), label: m.page_add_integration() }}
		title={m.add_integration_page_connect({ name: type.name })}
		summary={type.summary}
	/>
	<div class="grid max-w-5xl grid-cols-1 items-start gap-8 lg:grid-cols-2">
		{#if guide}<IntegrationGuide {guide} />{/if}
		<section aria-labelledby="connection">
			<h2 id="connection" class="mb-3 font-medium">{m.shared_connection()}</h2>
			{#if guide?.findsBroker}
				<div class="mb-4 grid">
					<BrokerSearch choose={(settings) => form?.fill(settings)} />
				</div>
			{/if}
			<SettingsForm
				bind:this={form}
				label={m.shared_integration_settings()}
				action={m.action_connect()}
				fields={formFields(ledfx.fieldsOf(type), guide)}
				save={add}
			/>
		</section>
	</div>
{:else}
	<NotFoundPage />
{/if}

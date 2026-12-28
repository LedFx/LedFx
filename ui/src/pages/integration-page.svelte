<script lang="ts">
	import PageSection from '$lib/components/page-section.svelte';
	import type { IntegrationId, Settings } from '$lib/api/types';
	import IntegrationConnection from '$lib/components/integration-connection.svelte';
	import IntegrationStatus from '$lib/components/integration-status.svelte';
	import IntegrationSwitch from '$lib/components/integration-switch.svelte';
	import NotUsable from '$lib/components/not-usable.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import MoreMenu from '$lib/components/more-menu.svelte';
	import RemoveDialog from '$lib/components/remove-dialog.svelte';
	import SettingsForm from '$lib/components/settings-form.svelte';
	import { formFields, GUIDES } from '$lib/integration-guides';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import NotFoundPage from './not-found-page.svelte';

	let { id }: { id: IntegrationId } = $props();
	const ledfx = useLedFx();
	const integration = $derived(ledfx.integration(id));
	const type = $derived(integration && ledfx.integrationType(integration.type));
	const guide = $derived(integration && GUIDES[integration.type]);

	const save = (changes: Settings) => ledfx.api.updateIntegration(id, changes);
	let removing = $state(false);
</script>

{#if integration}
	<PageHeader
		back={{ to: href({ name: 'settings' }), label: m.page_settings() }}
		title={integration.name}
		summary={type?.summary}
	>
		{#snippet status()}<IntegrationStatus {integration} />{/snippet}
		{#if integration.isLoaded}<IntegrationSwitch {integration} />{/if}
		<MoreMenu name={integration.name} remove={() => (removing = true)} />
	</PageHeader>
	<RemoveDialog
		bind:open={removing}
		name={integration.name}
		description={(guide?.removes ?? m.integration_page_remove_about)()}
		remove={() => ledfx.api.removeIntegration(id)}
		next={{ name: 'settings' }}
	/>

	{#if integration.isLoaded}
		<IntegrationConnection {integration} checks={guide?.checks.map((check) => check())} />
		<div class={['grid grid-cols-1 items-start gap-6', guide ? 'lg:grid-cols-2' : 'max-w-xl']}>
			{#if guide}
				<PageSection title={guide.use.title()}>
					<guide.use.part of={integration} />
				</PageSection>
			{/if}
			<PageSection title={m.shared_connection()}>
				{#if type?.canAdd}
					<SettingsForm
						label={m.shared_integration_settings()}
						fields={formFields(ledfx.fieldsOf(type), guide)}
						config={integration.config}
						secrets={integration.secrets}
						{save}
					/>
				{:else}
					<p class="panel p-4 text-sm text-muted-foreground">
						{m.integration_page_fixed()}
					</p>
				{/if}
			</PageSection>
		</div>
	{:else}
		<NotUsable what="integration" type={integration.type} isKnown={type !== undefined} />
	{/if}
{:else}
	<NotFoundPage />
{/if}

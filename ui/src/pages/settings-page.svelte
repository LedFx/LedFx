<script lang="ts">
	import InfoIcon from '@lucide/svelte/icons/info';
	import LogIcon from '@lucide/svelte/icons/scroll-text';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import RotateCwIcon from '@lucide/svelte/icons/rotate-cw';
	import type { Settings } from '$lib/api/types';
	import ClassicLink from '$lib/components/classic-link.svelte';
	import ConfigBackup from '$lib/components/config-backup.svelte';
	import ConfirmDialog from '$lib/components/confirm-dialog.svelte';
	import LanguageChoice from '$lib/components/language-choice.svelte';
	import IntegrationList from '$lib/components/integration-list.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import SendToLights from '$lib/components/send-to-lights.svelte';
	import SettingsForm from '$lib/components/settings-form.svelte';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';

	const ledfx = useLedFx();
	let restarting = $state(false);

	const save = (changes: Settings) => ledfx.api.updateConfig(changes);
</script>

<PageHeader title={m.page_settings()} summary={m.settings_summary()}>
	<div class="flex">
		<Button variant="ghost" size="lg" class="text-muted-foreground" href={href({ name: 'about' })}>
			<InfoIcon />{m.settings_about()}
		</Button>
		<Button variant="ghost" size="lg" class="text-muted-foreground" href={href({ name: 'log' })}>
			<LogIcon />{m.page_log()}
		</Button>
	</div>
	<Button variant="outline" size="lg" onclick={() => (restarting = true)}>
		<RotateCwIcon />{m.settings_restart()}
	</Button>
</PageHeader>

<div role="status">
	{#if ledfx.system?.restart_required}
		<div class="mb-6 flex flex-wrap items-center gap-x-4 gap-y-2 panel p-4 text-sm md:px-5">
			<p class="min-w-48 flex-1">{m.settings_restart_needed()}</p>
			<Button onclick={() => (restarting = true)}>{m.settings_restart_more()}</Button>
		</div>
	{/if}
</div>

<div class="grid grid-cols-1 items-start gap-6 lg:grid-cols-2">
	<section aria-labelledby="ledfx">
		<h2 id="ledfx" class="mb-3 font-medium">{m.shared_ledfx()}</h2>
		<SettingsForm
			label={m.settings_form()}
			fields={ledfx.fieldsOf(ledfx.settings.ledfx)}
			config={ledfx.config}
			{save}
		/>
	</section>
	<div class="grid gap-6">
		<section aria-labelledby="integrations">
			<div class="mb-3 flex items-center justify-between gap-2">
				<h2 id="integrations" class="font-medium">{m.settings_integrations()}</h2>
				<Button
					variant="outline"
					size="lg"
					class="-my-1.5"
					href={href({ name: 'add-integration' })}
				>
					<PlusIcon />{m.page_add_integration()}
				</Button>
			</div>
			<IntegrationList />
		</section>
		<SendToLights />
		<section aria-labelledby="backup">
			<h2 id="backup" class="mb-3 font-medium">{m.settings_backup()}</h2>
			<ConfigBackup />
		</section>
		<LanguageChoice />
	</div>
</div>

<div class="mt-6">
	<ClassicLink />
</div>

<ConfirmDialog
	bind:open={restarting}
	title={m.settings_restart_title()}
	description={m.settings_restart_description()}
	action={m.settings_restart_confirm()}
	confirm={ledfx.api.restart}
/>

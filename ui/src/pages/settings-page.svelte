<script lang="ts">
	import NoticeBox from '$lib/components/notice-box.svelte';
	import PageSection from '$lib/components/page-section.svelte';
	import InfoIcon from '@lucide/svelte/icons/info';
	import LogIcon from '@lucide/svelte/icons/scroll-text';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import RotateCwIcon from '@lucide/svelte/icons/rotate-cw';
	import type { Settings } from '$lib/api/types';
	import ByItself from '$lib/components/by-itself.svelte';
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
	<ByItself
		when={!!ledfx.system?.restart_required}
		says={m.settings_restart_needed()}
		action={{ label: m.settings_restart_more(), onClick: () => (restarting = true) }}
	>
		<NoticeBox class="flex flex-wrap items-center gap-x-4 gap-y-2">
			<p class="min-w-48 flex-1">{m.settings_restart_needed()}</p>
			<Button onclick={() => (restarting = true)}>{m.settings_restart_more()}</Button>
		</NoticeBox>
	</ByItself>
</div>

<div class="grid grid-cols-1 items-start gap-6 lg:grid-cols-2">
	<PageSection title={m.shared_ledfx()}>
		<SettingsForm
			label={m.settings_form()}
			fields={ledfx.fieldsOf(ledfx.settings.ledfx)}
			config={ledfx.config}
			helpInSight
			{save}
		/>
	</PageSection>
	<div class="grid gap-6">
		<PageSection title={m.settings_integrations()}>
			{#snippet actions()}
				<Button variant="outline" size="lg" href={href({ name: 'add-integration' })}>
					<PlusIcon />{m.page_add_integration()}
				</Button>
			{/snippet}
			<IntegrationList />
		</PageSection>
		<SendToLights />
		<PageSection title={m.settings_backup()}>
			<ConfigBackup />
		</PageSection>
		<LanguageChoice />
	</div>
</div>

<ConfirmDialog
	bind:open={restarting}
	title={m.settings_restart_title()}
	description={m.settings_restart_description()}
	action={m.settings_restart_confirm()}
	confirm={ledfx.api.restart}
/>

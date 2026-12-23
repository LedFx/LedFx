<!-- LedFx's whole config as a file: out, in, or back to nothing. -->
<script lang="ts">
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { toast } from 'svelte-sonner';
	import type { Imported } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { Switch } from '$lib/components/ui/switch';
	import { downloadJson } from '$lib/download';
	import { oldMappings } from '$lib/old-mappings';
	import { m } from '$lib/paraglide/messages.js';
	import ConfirmDialog from './confirm-dialog.svelte';
	import ImportedNotes from './imported-notes.svelte';
	const ledfx = useLedFx();

	let picker = $state<HTMLInputElement>();
	/** What was read from a file, and is to take the place of all. */
	let read = $state.raw<{ name: string; config: object }>();
	let importing = $state(false);
	let imported = $state.raw<Imported>();
	let exporting = $state(false);
	let withSecrets = $state(false);
	let resetting = $state(false);
	const mappings = oldMappings();

	async function save() {
		downloadJson('ledfx-config', await ledfx.api.exportConfig(withSecrets));
	}

	/** Before the question: a wrong file should frighten nobody. LedFx looks at the rest. */
	async function choose(file: File) {
		const config: unknown = await file
			.text()
			.then(JSON.parse)
			.catch(() => undefined);
		if (typeof config !== 'object' || config === null || Array.isArray(config)) {
			toast.error(m.config_backup_cant({ name: file.name }), {
				description: m.config_backup_not_a_config()
			});
			return;
		}
		read = { name: file.name, config };
		importing = true;
	}
	async function load() {
		imported = await ledfx.api.importConfig(read!.config);
		toast.success(m.config_backup_import_done());
	}
	async function reset() {
		await ledfx.api.resetConfig();
		toast.success(m.config_backup_reset_done());
	}
</script>

{#snippet row(name: string, help: string, action: string, onclick: () => void)}
	<li class="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 p-4 md:px-5">
		<div class="min-w-56 flex-1">
			<h3 class="text-sm font-medium">{name}</h3>
			<p class="text-sm text-muted-foreground">{help}</p>
		</div>
		<Button variant="outline" size="lg" {onclick}>{action}</Button>
	</li>
{/snippet}

<ul class="divide-y panel">
	{@render row(
		m.config_backup_export(),
		m.config_backup_export_about(),
		m.config_backup_export_button(),
		() => (exporting = true)
	)}
	{@render row(
		m.action_import(),
		m.config_backup_import_about(),
		m.config_backup_import_button(),
		() => picker?.click()
	)}
	{@render row(
		m.config_backup_reset(),
		m.config_backup_reset_about(),
		m.config_backup_reset_button(),
		() => (resetting = true)
	)}
	{#if mappings}
		{@render row(
			m.config_backup_mappings(),
			m.config_backup_mappings_about(),
			m.action_save(),
			() => downloadJson('ledfx-mappings', mappings)
		)}
	{/if}
</ul>

<ImportedNotes {imported} />

<input
	bind:this={picker}
	type="file"
	accept=".json,application/json"
	class="hidden"
	aria-label={m.config_backup_config_file()}
	onchange={({ currentTarget }) => {
		const file = currentTarget.files?.[0];
		currentTarget.value = ''; // so that the same file can be chosen again
		if (file) void choose(file);
	}}
/>
<ConfirmDialog
	bind:open={exporting}
	title={m.config_backup_export_title()}
	description={m.config_backup_export_description()}
	action={m.config_backup_export()}
	variant="default"
	confirm={save}
	onclosed={() => (withSecrets = false)}
>
	<label class="flex items-center justify-between gap-6 text-sm">
		<span>
			<span class="block font-medium">{m.config_backup_secrets()}</span>
			<span class="block text-muted-foreground">
				{m.config_backup_secrets_about()}
			</span>
		</span>
		<Switch bind:checked={withSecrets} />
	</label>
</ConfirmDialog>
<ConfirmDialog
	bind:open={importing}
	title={m.config_backup_import_title({ name: read?.name ?? '' })}
	description={m.config_backup_import_description()}
	action={m.action_import()}
	confirm={load}
/>
<ConfirmDialog
	bind:open={resetting}
	title={m.config_backup_reset_title()}
	description={m.config_backup_reset_description()}
	action={m.config_backup_reset()}
	confirm={reset}
/>

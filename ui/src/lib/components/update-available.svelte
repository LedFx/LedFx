<!-- Says that there is a newer LedFx, until somebody closes it. The next version says so again. -->
<script lang="ts">
	import { Button } from '$lib/components/ui/button';
	import { newsOf } from '$lib/newer';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { preferences } from '$lib/state/preferences.svelte';
	import ErrorText from './error-text.svelte';
	import NoticeBox from './notice-box.svelte';
	import UpdateDialog from './update-dialog.svelte';

	const ledfx = useLedFx();
	const release = $derived(newsOf(ledfx.updates));
	const last = $derived(ledfx.updates?.last_install);
	/** The last try didn't go, and nobody has read here why. */
	const failure = $derived(
		last && last.started_at !== preferences.readInstall ? ledfx.failedInstall : undefined
	);
	let open = $state(false);

	function close() {
		preferences.closeUpdate(release!.version);
		if (last) preferences.markInstallRead(last.started_at);
	}
</script>

{#if release && (failure || release.version !== preferences.closedUpdate)}
	<NoticeBox
		aria-labelledby="update-available"
		close={{ label: m.update_available_close(), run: close }}
	>
		<div class="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
			<div class="min-w-48 flex-1">
				<h2 id="update-available" class="text-base font-medium">
					{m.shared_update_out({ version: release.version })}
				</h2>
				<p class="text-muted-foreground">
					{ledfx.install.isUnderWay
						? m.update_available_under_way()
						: m.shared_update_have({ version: ledfx.updates!.current_version })}
				</p>
				{#if !ledfx.install.isUnderWay}<ErrorText message={failure} class="mt-1" />{/if}
			</div>
			<Button variant="outline" size="lg" onclick={() => (open = true)}>
				{ledfx.updates!.can_install ? m.update_available_update() : m.shared_whats_new()}
			</Button>
		</div>
	</NoticeBox>
{/if}
<UpdateDialog bind:open />

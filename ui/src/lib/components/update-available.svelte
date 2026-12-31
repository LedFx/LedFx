<!-- Says that there is a newer LedFx, until somebody closes it. The next version says so again. -->
<script lang="ts">
	import { Button } from '$lib/components/ui/button';
	import { isBeingChecked, newsOf } from '$lib/newer';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { preferences } from '$lib/state/preferences.svelte';
	import ByItself from './by-itself.svelte';
	import ErrorText from './error-text.svelte';
	import NoticeBox from './notice-box.svelte';
	import UpdateButton from './update-button.svelte';
	import UpdateDialog from './update-dialog.svelte';

	const ledfx = useLedFx();
	const release = $derived(newsOf(ledfx.updates));
	const install = $derived(ledfx.install);
	const last = $derived(ledfx.updates?.last_install);
	/** Why it didn't go, until somebody closes this: before LedFx ended for it, or after. */
	const failure = $derived.by(() => {
		if (install.isUnderWay) return;
		if (install.problem) return install.problem;
		return last && last.started_at !== preferences.readInstall ? ledfx.failedInstall : undefined;
	});
	const isNews = $derived(!!release && release.version !== preferences.closedUpdate);
	const title = $derived(
		release ? m.shared_update_out({ version: release.version }) : m.update_available_failed()
	);

	const subtitle = $derived.by(() => {
		const updates = ledfx.updates!;
		if (install.isUnderWay && !ledfx.isLost) return m.update_available_under_way();
		if (isBeingChecked(updates)) return updates.cannot_install_reason;
		return m.shared_update_have({ version: updates.current_version });
	});
	let open = $state(false);

	function close() {
		if (release) preferences.closeUpdate(release.version);
		if (last) preferences.markInstallRead(last.started_at);
		install.problem = undefined;
	}
</script>

<ByItself when={!!failure || isNews} says={failure ?? title} isBad={!!failure} onclose={close}>
	<NoticeBox
		aria-labelledby="update-available"
		close={{ label: release ? m.update_available_close() : m.action_close(), run: close }}
	>
		<div class="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
			<div class="min-w-48 flex-1">
				<h2 id="update-available" class="text-base font-medium">{title}</h2>
				<!-- Where the longest of them takes two lines, all have the room for that. -->
				<p class="text-muted-foreground max-[379px]:min-h-10">{subtitle}</p>
				<ErrorText message={failure} class="mt-1" />
			</div>
			{#if release}
				<div class="flex flex-wrap gap-2">
					<UpdateButton bind:open />
					<Button variant="outline" size="lg" onclick={() => (open = true)}>
						{m.shared_whats_new()}
					</Button>
				</div>
			{/if}
		</div>
	</NoticeBox>
</ByItself>
<UpdateDialog bind:open />

<!-- Says that there is a newer LedFx, until somebody closes it. The next version says so again. -->
<script lang="ts">
	import { Button } from '$lib/components/ui/button';
	import { newsOf } from '$lib/newer';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { preferences } from '$lib/state/preferences.svelte';
	import NoticeBox from './notice-box.svelte';
	import UpdateDialog from './update-dialog.svelte';

	const ledfx = useLedFx();
	const release = $derived(newsOf(ledfx.updates));
	let open = $state(false);
</script>

{#if release && release.version !== preferences.closedUpdate}
	<NoticeBox
		aria-labelledby="update-available"
		close={{
			label: m.update_available_close(),
			run: () => preferences.closeUpdate(release.version)
		}}
	>
		<div class="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
			<div>
				<h2 id="update-available" class="text-base font-medium">
					{m.shared_update_out({ version: release.version })}
				</h2>
				<p class="text-muted-foreground">
					{m.shared_update_have({ version: ledfx.updates!.current_version })}
				</p>
			</div>
			<Button variant="outline" size="lg" onclick={() => (open = true)}>
				{m.shared_whats_new()}
			</Button>
		</div>
	</NoticeBox>
{/if}
<UpdateDialog bind:open />

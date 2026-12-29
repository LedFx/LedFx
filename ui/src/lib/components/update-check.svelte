<!-- Whether there is a newer LedFx, as LedFx knows it, and a button to look now. -->
<script lang="ts">
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import { toast } from 'svelte-sonner';
	import type { Updates } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { focusTitle } from '$lib/focus';
	import { looksByItself, newerOf } from '$lib/newer';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { Submission } from '$lib/state/submission.svelte';
	import UpdateDialog from './update-dialog.svelte';

	const ledfx = useLedFx();
	const request = new Submission();
	const check = () =>
		request.run(async () => {
			ledfx.updates = await ledfx.api.checkForUpdate();
		});
	const turnOn = () =>
		request.run(async () => {
			await ledfx.api.updateConfig({ check_for_updates: true });
			await focusTitle();
			toast.success(m.update_check_by_itself());
		});
	let open = $state(false);

	const TEXTS: Record<Updates['status'], string> = {
		available: '',
		up_to_date: m.update_check_newest(),
		offline: m.update_check_offline(),
		turned_off: '', // said below, whatever a look has found meanwhile
		not_checked: '',
		check_failed: m.update_check_failed(),
		not_a_release: m.update_check_no_release()
	};
	const updates = $derived(ledfx.updates);
	const release = $derived(newerOf(updates));
	const text = $derived.by(() => {
		if (request.failed) return request.problem; // none once LedFx is back: that look found nothing out
		const status = updates?.last_check_failed ? 'check_failed' : updates?.status;
		return status && TEXTS[status];
	});
</script>

<div class="flex flex-wrap items-center gap-x-4 gap-y-2">
	{#if release}
		<Button size="lg" onclick={() => (open = true)}>{m.shared_whats_new()}</Button>
	{/if}
	<Button size="lg" variant="outline" disabled={request.busy} onclick={check}>
		{request.busy ? m.update_check_looking() : m.update_check_button()}
	</Button>
	<div role="status" class="text-sm">
		{#if release}<p>{m.shared_update_out({ version: release.version })}</p>{/if}
		{#if text}<p>{text}</p>{:else if request.over}<p class="invisible">{request.over}</p>{/if}
	</div>
	{#if looksByItself(ledfx) === false || looksByItself(ledfx) === null}
		<p class="basis-full text-sm text-muted-foreground">
			<ParaglideMessage message={m.update_check_not_by_itself}>
				{#snippet on({ children })}
					<button type="button" class="text-link" onclick={turnOn}>{@render children?.()}</button>
				{/snippet}
			</ParaglideMessage>
		</p>
	{/if}
</div>
<UpdateDialog bind:open />

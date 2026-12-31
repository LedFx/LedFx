<!-- Whether there is a newer LedFx, as LedFx knows it, and a button to look now. -->
<script lang="ts">
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import type { Updates } from '$lib/api/types';
	import { focusTitle } from '$lib/focus';
	import { isBeingChecked, looksByItself, newerOf } from '$lib/newer';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { Submission } from '$lib/state/submission.svelte';
	import UpdateButton from './update-button.svelte';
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
		});

	const byItself = $derived(looksByItself(ledfx));
	const isOff = $derived(byItself === false || byItself === null);
	/** Once somebody turns it on, what that says takes the place of the question. */
	let wasOff = $state(false);
	$effect(() => {
		if (isOff) wasOff = true;
	});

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
	let open = $state(false);
	const text = $derived.by(() => {
		if (request.failed) return; // that look found nothing out
		const status = updates?.last_check_failed ? 'check_failed' : updates?.status;
		return status && TEXTS[status];
	});
</script>

<div class="grid gap-2">
	<div class="flex flex-wrap items-center gap-x-4 gap-y-2">
		<UpdateButton bind:open {check} isChecking={request.busy} />
		<!-- It has room for two lines from the start, beside the button or under it. -->
		<div role="status" class="flex min-h-10 min-w-48 flex-1 flex-col text-sm sm:justify-center">
			{#if request.problem}
				<p>{request.problem}</p>
			{:else if updates && release}
				<p>
					{#if ledfx.install.isUnderWay}
						{m.update_available_under_way()}
					{:else if isBeingChecked(updates)}
						{updates.cannot_install_reason}
					{:else}
						<ParaglideMessage message={m.update_check_out} inputs={{ version: release.version }}>
							{#snippet news({ children })}
								<button type="button" class="text-link" onclick={() => (open = true)}>
									{@render children?.()}
								</button>
							{/snippet}
						</ParaglideMessage>
					{/if}
				</p>
			{:else if text}
				<p>{text}</p>
			{/if}
		</div>
	</div>
	{#if wasOff && byItself}
		<p role="status" class="text-sm text-muted-foreground">{m.update_check_by_itself()}</p>
	{:else if isOff}
		<p class="text-sm text-muted-foreground">
			<ParaglideMessage message={m.update_check_not_by_itself}>
				{#snippet on({ children })}
					<button type="button" class="text-link" onclick={turnOn}>{@render children?.()}</button>
				{/snippet}
			</ParaglideMessage>
		</p>
	{/if}
</div>
<UpdateDialog bind:open />

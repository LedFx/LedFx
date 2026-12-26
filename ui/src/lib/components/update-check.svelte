<!-- Whether there is a newer LedFx. It asks when somebody wants to know, since LedFx asks GitHub then. -->
<script lang="ts">
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import type { Updates } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { Submission } from '$lib/state/submission.svelte';
	import OutsideLink from './outside-link.svelte';
	const ledfx = useLedFx();

	let updates = $state.raw<Updates>();
	const request = new Submission();
	const check = () => request.run(async () => (updates = await ledfx.api.checkForUpdate()));

	const TEXTS: Record<Updates['status'], string> = {
		available: '',
		up_to_date: m.update_check_newest(),
		offline: m.update_check_offline(),
		turned_off: m.update_check_turned_off(),
		not_checked: m.update_check_failed(),
		check_failed: m.update_check_failed(),
		not_a_release: m.update_check_no_release()
	};
	// The address comes from outside LedFx. A link may only lead to a page, not run anything.
	const page = $derived(
		updates?.latest?.url.startsWith('https://') ? updates.latest.url : undefined
	);
	const status = $derived(updates?.last_check_failed ? 'check_failed' : updates?.status);
	const text = $derived(request.problem ?? (status && TEXTS[status]));
</script>

<div class="flex flex-wrap items-center gap-x-4 gap-y-2">
	<Button size="lg" variant="outline" disabled={request.busy} onclick={check}>
		{request.busy ? m.update_check_looking() : m.update_check_button()}
	</Button>
	<p role="status" class="text-sm">
		{#if updates?.status === 'available' && updates.latest}
			{@const version = m.update_check_latest({ version: updates.latest.version })}
			{#if page}<OutsideLink href={page}>{version}</OutsideLink>{:else}{version}{/if}
		{:else}
			{text}
		{/if}
	</p>
</div>

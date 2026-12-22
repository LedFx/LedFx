<!-- After an update of LedFx that changed the setup: says so on every page, until someone has read it. -->
<script lang="ts">
	import { Button } from '$lib/components/ui/button';
	import * as Dialog from '$lib/components/ui/dialog';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { Submission } from '$lib/state/submission.svelte';
	import { findingsOf } from '$lib/update-report';
	import ErrorText from './error-text.svelte';

	const ledfx = useLedFx();
	const submission = new Submission();
	let open = $state(false);

	const report = $derived(ledfx.updateReport);
	const findings = $derived(report ? findingsOf(report, ledfx.nameOf) : []);

	const dismiss = () =>
		submission.run(async () => {
			await ledfx.api.dismissUpdateReport();
			open = false;
		});
</script>

{#if findings.length > 0}
	<p class="bg-accent banner">
		{m.update_notice_changed()}
		<button type="button" class="underline underline-offset-4" onclick={() => (open = true)}>
			{m.update_notice_see()}
		</button>
	</p>
{/if}

<Dialog.Root bind:open onOpenChangeComplete={() => submission.clear()}>
	<Dialog.Content>
		<Dialog.Header>
			<Dialog.Title>{m.update_notice_title()}</Dialog.Title>
			<Dialog.Description>{m.update_notice_rest()}</Dialog.Description>
		</Dialog.Header>
		<ul class="grid max-h-[50dvh] gap-3 overflow-y-auto text-sm">
			{#each findings as { text, light } (text)}
				<li>
					{text}
					{#if light}
						<a
							href={href({ name: 'light-settings', id: light })}
							class="text-link"
							onclick={() => (open = false)}
						>
							{m.update_notice_open_settings()}
						</a>
					{/if}
				</li>
			{/each}
		</ul>
		{#if report?.backup}
			<p class="text-sm text-muted-foreground">
				{m.update_notice_backup()}
				<span class="block break-all">{report.backup}</span>
			</p>
		{/if}
		<ErrorText message={submission.problem} />
		<Dialog.Footer>
			<Button size="lg" disabled={submission.busy} onclick={dismiss}>
				{m.update_notice_dismiss()}
			</Button>
		</Dialog.Footer>
	</Dialog.Content>
</Dialog.Root>

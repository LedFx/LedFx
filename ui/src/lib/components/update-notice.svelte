<!-- After an update of LedFx that changed the setup: says so on every page, until someone has read it. -->
<script lang="ts">
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import { Button } from '$lib/components/ui/button';
	import * as Dialog from '$lib/components/ui/dialog';
	import { docsUrl } from '$lib/docs';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { Submission } from '$lib/state/submission.svelte';
	import { findingsOf } from '$lib/update-report';
	import ErrorText from './error-text.svelte';
	import OutsideLink from './outside-link.svelte';

	const ledfx = useLedFx();
	const submission = new Submission();
	let open = $state(false);

	const report = $derived(ledfx.updateReport);
	const findings = $derived(report ? findingsOf(report, ledfx.nameOf) : []);
	/** The configs of LedFx 2 had no version. */
	const isFromLedFx2 = $derived(report?.from === 0);
	const guide = $derived(docsUrl(ledfx.system, 'guide/coming_from_ledfx_2.html'));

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
			<Dialog.Description>
				{#if isFromLedFx2}
					<ParaglideMessage message={m.update_notice_rest_and_page}>
						{#snippet link({ children })}
							<OutsideLink href={guide}>{@render children?.()}</OutsideLink>
						{/snippet}
					</ParaglideMessage>
				{:else}
					{m.update_notice_rest()}
				{/if}
			</Dialog.Description>
		</Dialog.Header>
		<ul class="grid max-h-[50dvh] gap-3 overflow-y-auto text-sm">
			{#each findings as { text, opens } (text)}
				<li>
					{text}
					{#if opens}
						<a href={href(opens.address)} class="text-link" onclick={() => (open = false)}>
							{opens.label}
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
		<ErrorText message={submission.problem} over={submission.over} />
		<Dialog.Footer>
			<Button size="lg" disabled={submission.busy} onclick={dismiss}>
				{m.update_notice_dismiss()}
			</Button>
		</Dialog.Footer>
	</Dialog.Content>
</Dialog.Root>

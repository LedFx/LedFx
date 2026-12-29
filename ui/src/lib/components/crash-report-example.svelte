<!-- What a crash report holds, for whoever is asked whether LedFx may send them. -->
<script lang="ts">
	import { untrack, type Snippet } from 'svelte';
	import * as Dialog from '$lib/components/ui/dialog';
	import { m } from '$lib/paraglide/messages.js';
	import { connection } from '$lib/state/connection.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { Submission } from '$lib/state/submission.svelte';
	import CopyButton from './copy-button.svelte';
	import ErrorText from './error-text.svelte';

	/** children: the words that open it, in a sentence. */
	let { children }: { children?: Snippet } = $props();
	const ledfx = useLedFx();
	const request = new Submission();
	let report = $state.raw<string>();

	let open = $state(false);
	const load = () =>
		request.run(async () => {
			report = JSON.stringify(await ledfx.api.crashReportExample(), null, 2);
		});
	$effect(() => {
		void connection.times; // what LedFx didn't answer goes again
		if (open && !untrack(() => report)) void untrack(load);
	});
</script>

<Dialog.Root bind:open>
	<Dialog.Content class="sm:max-w-2xl">
		<Dialog.Header>
			<Dialog.Title>{m.crash_report_example_title()}</Dialog.Title>
			<Dialog.Description>{m.crash_report_example_about()}</Dialog.Description>
		</Dialog.Header>
		<ErrorText message={request.problem} over={request.over} />
		{#if report}
			<!-- It scrolls, so the keyboard has to reach it. -->
			<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
			<pre
				role="region"
				aria-label={m.crash_report_example_report()}
				tabindex="0"
				class="max-h-[50dvh] min-w-0 overflow-auto rounded-md bg-muted p-3 text-xs">{report}</pre>
			<div class="justify-self-end">
				<CopyButton label={m.crash_report_example_copy()} text={report} />
			</div>
		{/if}
	</Dialog.Content>
	<!-- Last, as a space after it would be one in the sentence. -->
	<Dialog.Trigger class="text-link">{@render children?.()}</Dialog.Trigger>
</Dialog.Root>

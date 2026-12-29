<!-- What a crash report holds, for whoever is asked whether LedFx may send them. -->
<script lang="ts">
	import { untrack, type Snippet } from 'svelte';
	import * as Dialog from '$lib/components/ui/dialog';
	import { m } from '$lib/paraglide/messages.js';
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
	function load(opens: boolean) {
		if (!opens || report || request.busy) return;
		void request.run(async () => {
			report = JSON.stringify(await ledfx.api.crashReportExample(), null, 2);
		});
	}
	$effect(() => {
		// LedFx didn't answer, and is back.
		if (request.over) untrack(() => load(open));
	});
</script>

<Dialog.Root bind:open onOpenChange={load}>
	<Dialog.Content class="sm:max-w-2xl">
		<Dialog.Header>
			<Dialog.Title>{m.crash_report_example_title()}</Dialog.Title>
			<Dialog.Description>{m.crash_report_example_about()}</Dialog.Description>
		</Dialog.Header>
		<!-- As high from the start: it can come by itself, once LedFx is back. -->
		{#if report}
			<!-- It scrolls, so the keyboard has to reach it. -->
			<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
			<pre
				role="region"
				aria-label={m.crash_report_example_report()}
				tabindex="0"
				class="h-[50dvh] min-w-0 overflow-auto rounded-md bg-muted p-3 text-xs">{report}</pre>
		{:else}
			<div class="grid h-[50dvh] place-content-center rounded-md bg-muted p-3 text-center">
				<ErrorText message={request.problem} />
				{#if !request.problem}<p class="sr-only" role="status">{m.shared_loading()}</p>{/if}
			</div>
		{/if}
		<div class={['justify-self-end', !report && 'invisible']}>
			<CopyButton label={m.crash_report_example_copy()} text={report ?? ''} />
		</div>
	</Dialog.Content>
	<!-- Last, as a space after it would be one in the sentence. -->
	<Dialog.Trigger class="text-link">{@render children?.()}</Dialog.Trigger>
</Dialog.Root>

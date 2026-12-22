<!--
	Asks once whether LedFx may send crash reports, while nobody has answered. No answer is a no: whoever
	closes it isn't asked again in this browser, and the settings have the switch.
-->
<script lang="ts">
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import XIcon from '@lucide/svelte/icons/x';
	import { toast } from 'svelte-sonner';
	import { ROOT } from '$lib/api/address';
	import { Button } from '$lib/components/ui/button';
	import { docsUrl } from '$lib/docs';
	import { focusTitle } from '$lib/focus';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { preferences } from '$lib/state/preferences.svelte';
	import { Submission } from '$lib/state/submission.svelte';
	import ErrorText from './error-text.svelte';
	import IconButton from './icon-button.svelte';
	import OutsideLink from './outside-link.svelte';

	const ledfx = useLedFx();
	const submission = new Submission();

	const asks = $derived(
		ledfx.config.crash_reports === null &&
			!preferences.crashReportsClosed &&
			// It sends none then, or can't keep the answer.
			!ledfx.system?.offline &&
			!ledfx.system?.config_error
	);
	const answer = (crash_reports: boolean) =>
		submission.run(async () => {
			await ledfx.api.updateConfig({ crash_reports });
			await focusTitle();
			toast.success(crash_reports ? m.crash_report_question_on() : m.crash_report_question_off());
		});
</script>

{#if asks}
	<section
		aria-labelledby="crash-reports"
		class="relative mb-6 panel p-4 pr-14 text-sm md:p-5 md:pr-14"
	>
		<h2 id="crash-reports" class="font-medium">{m.crash_report_question_title()}</h2>
		<p class="mt-1 max-w-prose text-muted-foreground">
			<ParaglideMessage message={m.crash_report_question_about}>
				{#snippet example({ children })}
					<OutsideLink href="{ROOT}/api/v2/system/crash-report-example">
						{@render children?.()}
					</OutsideLink>
				{/snippet}
				{#snippet privacy({ children })}
					<OutsideLink href={docsUrl(ledfx.system?.is_release ?? false, 'privacy.html')}>
						{@render children?.()}
					</OutsideLink>
				{/snippet}
			</ParaglideMessage>
		</p>
		<div class="mt-3 flex flex-wrap gap-2">
			<Button variant="outline" disabled={submission.busy} onclick={() => answer(true)}>
				{m.crash_report_question_yes()}
			</Button>
			<Button variant="outline" disabled={submission.busy} onclick={() => answer(false)}>
				{m.crash_report_question_no()}
			</Button>
		</div>
		<ErrorText message={submission.problem} class="mt-2" />
		<IconButton
			label={m.crash_report_question_close()}
			title={m.action_close()}
			icon={XIcon}
			class="absolute top-2 right-2 text-muted-foreground"
			onclick={() => {
				preferences.closeCrashReports();
				void focusTitle();
			}}
		/>
	</section>
{/if}

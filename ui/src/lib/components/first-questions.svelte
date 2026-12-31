<!--
	Asks once what LedFx may send by itself, as long as nobody has answered. No answer is a no: whoever
	closes it isn't asked again in this browser, and the settings have the switches.
-->
<script lang="ts">
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import type { Snippet } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { Button } from '$lib/components/ui/button';
	import { Checkbox } from '$lib/components/ui/checkbox';
	import { Label } from '$lib/components/ui/label';
	import { docsUrl } from '$lib/docs';
	import { focusTitle } from '$lib/focus';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { preferences } from '$lib/state/preferences.svelte';
	import { Submission } from '$lib/state/submission.svelte';
	import { looksByItself } from '$lib/newer';
	import ByItself from './by-itself.svelte';
	import CrashReportExample from './crash-report-example.svelte';
	import ErrorText from './error-text.svelte';
	import NoticeBox from './notice-box.svelte';
	import OutsideLink from './outside-link.svelte';

	const ledfx = useLedFx();
	const uid = $props.id();
	const submission = new Submission();

	// With --offline it sends nothing. With a fault in its config it can't keep the answers.
	const canAsk = $derived(
		!preferences.questionsClosed && !ledfx.system?.offline && !ledfx.system?.config_error
	);
	const asksUpdates = $derived(canAsk && looksByItself(ledfx) === null);
	const asksReports = $derived(canAsk && ledfx.config.crash_reports === null);

	let updates = $state(false);
	let reports = $state(false);
	// A question that comes back, as somebody took the answer away elsewhere, begins without one.
	$effect(() => {
		if (!asksUpdates) updates = false;
		if (!asksReports) reports = false;
	});
	/** Both at once, so that LedFx never keeps only one of them. An empty box is a no. */
	const save = (event: SubmitEvent) => {
		event.preventDefault();
		void submission.run(async () => {
			await ledfx.api.updateConfig({
				...(asksUpdates && { check_for_updates: updates }),
				...(asksReports && { crash_reports: reports })
			});
			await focusTitle();
			toast.success(m.shared_saved());
		});
	};
</script>

{#snippet choice(key: string, name: string, about: Snippet)}
	<div class="flex items-start gap-3">
		<Checkbox
			id="{uid}-{key}"
			aria-describedby="{uid}-{key}-about"
			class="mt-0.5"
			bind:checked={
				() => (key === 'updates' ? updates : reports),
				(value) => (key === 'updates' ? (updates = value) : (reports = value))
			}
		/>
		<div class="min-w-0">
			<Label for="{uid}-{key}">{name}</Label>
			<p id="{uid}-{key}-about" class="mt-1 max-w-prose text-muted-foreground">
				{@render about()}
			</p>
		</div>
	</div>
{/snippet}
{#snippet aboutUpdates()}{m.first_questions_updates_about()}{/snippet}
{#snippet aboutReports()}
	<ParaglideMessage message={m.first_questions_reports_about}>
		{#snippet example({ children })}
			<CrashReportExample>{@render children?.()}</CrashReportExample>
		{/snippet}
	</ParaglideMessage>
{/snippet}

<ByItself when={asksUpdates || asksReports}>
	<NoticeBox
		aria-labelledby="{uid}-title"
		close={{ label: m.first_questions_close(), run: () => preferences.closeQuestions() }}
	>
		<h2 id="{uid}-title" class="text-base font-medium">
			{m.first_questions_title({ count: Number(asksUpdates) + Number(asksReports) })}
		</h2>
		<form onsubmit={save} class="mt-3 grid gap-4">
			{#if asksUpdates}{@render choice('updates', m.first_questions_updates(), aboutUpdates)}{/if}
			{#if asksReports}{@render choice('reports', m.first_questions_reports(), aboutReports)}{/if}
			<p class="max-w-prose text-muted-foreground">{m.first_questions_no()}</p>
			<ErrorText message={submission.problem} over={submission.over} />
			<div class="flex flex-wrap items-center gap-x-5 gap-y-2">
				<Button type="submit" variant="outline" size="lg" disabled={submission.busy}>
					{m.action_save()}
				</Button>
				<OutsideLink href={docsUrl(ledfx.system, 'privacy.html')}>
					{m.first_questions_privacy()}
				</OutsideLink>
			</div>
		</form>
	</NoticeBox>
</ByItself>

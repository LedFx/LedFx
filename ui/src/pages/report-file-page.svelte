<script lang="ts">
	import { onDestroy } from 'svelte';
	import CircleDotIcon from '@lucide/svelte/icons/circle-dot';
	import DownloadIcon from '@lucide/svelte/icons/download';
	import SquareIcon from '@lucide/svelte/icons/square';
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import ErrorText from '$lib/components/error-text.svelte';
	import OpenRow from '$lib/components/open-row.svelte';
	import OutsideLink from '$lib/components/outside-link.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import PageSection from '$lib/components/page-section.svelte';
	import RunningTime from '$lib/components/running-time.svelte';
	import ScrollText from '$lib/components/scroll-text.svelte';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { getLocale } from '$lib/paraglide/runtime.js';
	import { knownOf, reportUrl } from '$lib/problem-report';
	import { keepFocus } from '$lib/focus';
	import { asTime } from '$lib/progress';
	import { href } from '$lib/router.svelte';
	import { attempt } from '$lib/state/attempt';
	import { connection } from '$lib/state/connection.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { Reading } from '$lib/state/reading.svelte';

	const ledfx = useLedFx();
	const problem = ledfx.problem;
	problem.opens();
	const made = $derived(problem.made);
	const state = $derived.by(() => {
		if (problem.isSaving) return 'saving';
		if (problem.isRunning) return 'running';
		if (made?.isSaved && problem.now?.state === 'stopped') return 'saved';
		if (problem.now?.state === 'stopped') return 'stopped';
		return problem.isLost ? 'lost' : 'none';
	});
	/** Nobody has recorded anything yet. */
	const isNew = $derived(state === 'none' || state === 'lost');
	const showsFiles = $derived(state !== 'running' && state !== 'saving');

	const page = new AbortController();
	onDestroy(() => page.abort());
	const reading = new Reading(() => problem.look(page.signal));
	$effect(() => {
		void connection.times; // what LedFx didn't answer goes again
		if (showsFiles && problem.now) void reading.read();
	});

	async function press(failure: string, action: () => Promise<void>) {
		await attempt(failure, action);
		void keepFocus(); // the button has given way to others
	}
	function readAgain() {
		reading.problem = undefined; // the page says again what it waits for
		void reading.read();
		void keepFocus();
	}
	const start = () => press(m.report_file_cant_start(), () => problem.start());
	const finish = () => press(m.report_file_not_made(), () => problem.stopAndSave());
	const cancel = () => press(m.report_file_cant_cancel(), () => problem.cancel());

	const about = $derived(
		{
			none: m.report_file_record_about(),
			lost: m.report_file_lost(),
			running: m.report_file_running_about(),
			saving: m.report_file_running_about(),
			stopped: problem.now?.ended_by_itself ? m.report_file_stopped() : m.report_file_ready(),
			saved: m.report_file_saved()
		}[state]
	);
	const inKilobytes = new Intl.NumberFormat(getLocale(), { style: 'unit', unit: 'kilobyte' });
	const sizeOf = (text: string) => inKilobytes.format(Math.ceil(new Blob([text]).size / 1000));
</script>

{#snippet failure(problem: string)}
	<div class="grid justify-items-center gap-3">
		<ErrorText message={problem} />
		<Button variant="outline" onclick={readAgain}>{m.action_try_again()}</Button>
	</div>
{/snippet}

<PageHeader
	back={{ to: href({ name: 'about' }), label: m.page_about() }}
	title={m.page_report_file()}
	summary={m.report_file_summary()}
/>

<div class="grid max-w-4xl grid-cols-1 gap-6">
	<PageSection title={m.report_file_record()} {about}>
		<p role="status" class="sr-only">{state === 'none' ? '' : about}</p>
		<div class="flex min-h-10 flex-wrap items-center gap-3">
			{#if isNew}
				<Button size="lg" onclick={start}><CircleDotIcon />{m.report_file_start()}</Button>
			{:else if state === 'running' || state === 'saving'}
				<!-- First, so that a second press on "Start" doesn't stop it. -->
				<p class="flex h-10 min-w-40 items-center gap-2 text-sm font-medium">
					{#if state === 'running'}
						<span class="size-2.5 rounded-full bg-destructive" aria-hidden="true"></span>
						{m.report_file_recording()}
						<RunningTime progress={problem.time} />
					{:else}
						{m.report_file_making()}
					{/if}
				</p>
				<Button size="lg" disabled={state === 'saving'} onclick={finish}>
					<SquareIcon />{m.report_file_stop()}
				</Button>
				<Button size="lg" variant="ghost" disabled={state === 'saving'} onclick={cancel}>
					{m.report_file_cancel()}
				</Button>
			{:else}
				{#if state === 'stopped'}
					<Button size="lg" onclick={finish}><DownloadIcon />{m.report_file_save_button()}</Button>
				{/if}
				<Button size="lg" variant="outline" onclick={start}>
					<CircleDotIcon />{m.report_file_again()}
				</Button>
				<p class="text-sm text-muted-foreground">
					{m.report_file_length({ time: asTime(problem.time.position) })}
				</p>
			{/if}
		</div>
	</PageSection>

	{#if showsFiles}
		<PageSection title={m.report_file_look()} about={m.report_file_look_about()}>
			<!-- As high as the whole list will be: "Save" is below. -->
			{#if made}
				<div class="min-h-110.5 panel">
					<ul class="divide-y overflow-hidden rounded-[inherit]">
						{#each made.files as { name, text } (name)}
							<li>
								<OpenRow {name} note={sizeOf(text)}>
									<ScrollText label={name} {text} />
								</OpenRow>
							</li>
						{/each}
					</ul>
					{#if reading.problem}
						<div class="border-t p-4">{@render failure(reading.problem)}</div>
					{:else if !made.hasRecording}
						<p class="border-t p-4 text-center text-sm text-muted-foreground">
							{m.report_file_short_recording()}
						</p>
					{/if}
				</div>
			{:else}
				<div class="grid h-110.5 content-start justify-center panel p-4 text-center">
					{#if reading.problem}
						{@render failure(reading.problem)}
					{:else}
						<p role="status" class="text-sm text-muted-foreground">{m.report_file_making()}</p>
					{/if}
				</div>
			{/if}
		</PageSection>

		<PageSection
			title={isNew ? m.report_file_save_now() : m.report_file_add()}
			about={isNew ? m.report_file_save_now_about() : undefined}
		>
			{#if state !== 'stopped'}
				<Button
					size="lg"
					variant="outline"
					disabled={!made}
					onclick={() => made && problem.save(made)}
				>
					<DownloadIcon />
					{isNew ? m.report_file_save_button() : m.report_file_save_again()}
				</Button>
			{/if}
			<p class="mt-3 max-w-prose text-sm">
				<ParaglideMessage message={m.report_file_drop}>
					{#snippet form({ children })}
						<OutsideLink href={reportUrl(knownOf(ledfx.system!, ledfx.updates))}>
							{@render children?.()}
						</OutsideLink>
					{/snippet}
				</ParaglideMessage>
			</p>
		</PageSection>
	{/if}
</div>

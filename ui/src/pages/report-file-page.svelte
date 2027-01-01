<script lang="ts">
	import { onDestroy } from 'svelte';
	import DownloadIcon from '@lucide/svelte/icons/download';
	import RotateCwIcon from '@lucide/svelte/icons/rotate-cw';
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import type { SupportPackage } from '$lib/api/v2/system';
	import ErrorText from '$lib/components/error-text.svelte';
	import OpenRow from '$lib/components/open-row.svelte';
	import OutsideLink from '$lib/components/outside-link.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import PageSection from '$lib/components/page-section.svelte';
	import ScrollText from '$lib/components/scroll-text.svelte';
	import { Button } from '$lib/components/ui/button';
	import { download } from '$lib/download';
	import { m } from '$lib/paraglide/messages.js';
	import { getLocale } from '$lib/paraglide/runtime.js';
	import { knownOf, reportUrl } from '$lib/problem-report';
	import { href } from '$lib/router.svelte';
	import { attempt } from '$lib/state/attempt';
	import { connection } from '$lib/state/connection.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { Reading } from '$lib/state/reading.svelte';
	import { dayAndTime } from '$lib/text';

	const ledfx = useLedFx();
	let made = $state.raw<SupportPackage & { at: Date }>();
	/** Somebody asked for it: the first one is made without that. */
	let isMaking = $state(false);
	const page = new AbortController();
	onDestroy(() => page.abort());
	const make = async () => {
		made = { ...(await ledfx.api.supportPackage(page.signal)), at: new Date() };
	};
	// Asked twice while the connection broke: what comes second mustn't replace a newer one.
	const reading = new Reading(async () => {
		if (!made) await make();
	});
	const isRecording = $derived(isMaking || !(made || reading.problem));
	$effect(() => {
		void connection.times; // what LedFx didn't answer goes again
		if (!made) void reading.read();
	});

	/** After somebody did again what doesn't work: the log has it only now. */
	async function makeAgain() {
		await attempt(m.report_file_not_made(), () =>
			// Whoever left the page doesn't wait for it any more.
			make().catch((error: unknown) => {
				if (!page.signal.aborted) throw error;
			})
		);
	}

	async function press() {
		isMaking = true;
		await (made ? makeAgain() : reading.read());
		isMaking = false;
	}

	const inKilobytes = new Intl.NumberFormat(getLocale(), { style: 'unit', unit: 'kilobyte' });
	const sizeOf = (text: string) => inKilobytes.format(Math.ceil(new Blob([text]).size / 1000));

	function save({ file_name, zip_base64 }: SupportPackage) {
		const bytes = Uint8Array.from(atob(zip_base64), (each) => each.charCodeAt(0));
		download(file_name, new Blob([bytes], { type: 'application/zip' }));
	}
</script>

<PageHeader
	back={{ to: href({ name: 'about' }), label: m.page_about() }}
	title={m.page_report_file()}
	summary={m.report_file_summary()}
/>

<div class="grid max-w-4xl grid-cols-1 gap-6">
	<PageSection title={m.report_file_record()} about={m.report_file_record_about()}>
		{#snippet actions()}
			<Button variant="outline" disabled={isRecording} onclick={press}>
				<RotateCwIcon />
				{#if isRecording}
					{m.report_file_making_again()}
				{:else if reading.problem}
					{m.action_try_again()}
				{:else}
					{m.report_file_again()}
				{/if}
			</Button>
		{/snippet}
	</PageSection>

	<PageSection title={m.report_file_look()} about={m.report_file_look_about()}>
		{#if made}
			<ul class="divide-y overflow-hidden panel">
				{#each made.files as { name, text } (name)}
					<li>
						<OpenRow {name} note={sizeOf(text)}>
							<ScrollText label={name} {text} />
						</OpenRow>
					</li>
				{/each}
			</ul>
		{:else}
			<!-- As high as the list will be: "Save" is below. -->
			<div class="grid h-98.25 content-start justify-center panel p-4 text-center">
				{#if reading.problem && !isRecording}
					<ErrorText message={reading.problem} />
				{:else}
					<p role="status" class="text-sm text-muted-foreground">{m.report_file_making()}</p>
				{/if}
			</div>
		{/if}
	</PageSection>

	<PageSection title={m.report_file_save()}>
		<div class="flex items-center gap-3">
			<Button size="lg" disabled={!made || isMaking} onclick={() => save(made!)}>
				<DownloadIcon />{m.report_file_save_button()}
			</Button>
			<!-- With the day: a page can stay open over night. Two lines have room, so nothing moves. -->
			<p
				role="status"
				class="flex min-h-10 min-w-0 flex-1 items-center text-sm text-muted-foreground"
			>
				{#if isMaking}
					{m.report_file_recording()}
				{:else if made}
					{m.report_file_made({ when: dayAndTime(made.at) })}
				{/if}
			</p>
		</div>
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
</div>

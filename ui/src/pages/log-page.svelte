<script lang="ts">
	import DownloadIcon from '@lucide/svelte/icons/download';
	import FileArchiveIcon from '@lucide/svelte/icons/file-archive';
	import type { LogLine } from '$lib/api/types';
	import NoMatch from '$lib/components/no-match.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import SearchField from '$lib/components/search-field.svelte';
	import Switcher from '$lib/components/switcher.svelte';
	import { Button } from '$lib/components/ui/button';
	import { downloadText } from '$lib/download';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { isFound, timeOfDay } from '$lib/text';

	const MOST_LINES = 1000;
	const LEVELS = [
		{ key: 'all', label: m.log_everything() },
		{ key: 'problems', label: m.log_problems() }
	] as const;

	const ledfx = useLedFx();
	/** The newest first. */
	let lines = $state.raw<LogLine[]>([]);
	let search = $state('');
	let level = $state<(typeof LEVELS)[number]['key']>('all');
	let field = $state<SearchField>();
	function showAll() {
		search = '';
		level = 'all';
		field?.focus();
	}
	const shown = $derived(
		lines.filter(
			(line) =>
				(level === 'all' || line.level !== 'info') && isFound(search, line.text, line.source)
		)
	);

	$effect(() =>
		ledfx.onLog((next, missed) => {
			const gap: LogLine[] = missed
				? [
						{
							time: next[0]!.time,
							level: 'warning',
							source: '',
							text: m.log_missed({ count: missed })
						}
					]
				: [];
			lines = [...[...gap, ...next].reverse(), ...lines].slice(0, MOST_LINES);
		})
	);

	const isError = ({ level }: LogLine) => level === 'error' || level === 'critical';
	/** In a file, where the days follow each other: 2026-12-21 17:05:09. */
	const asText = (line: LogLine) =>
		`${new Date(line.time).toLocaleString('sv')} ${line.level.toUpperCase()} ${line.source}: ${line.text}`;
</script>

<PageHeader
	back={{ to: href({ name: 'settings' }), label: m.page_settings() }}
	title={m.page_log()}
	summary={m.log_summary()}
>
	<Button
		variant="outline"
		size="lg"
		disabled={shown.length === 0}
		onclick={() =>
			downloadText('ledfx-log', 'txt', shown.toReversed().map(asText).join('\n') + '\n')}
	>
		<DownloadIcon />{m.log_save()}
	</Button>
	<Button variant="outline" size="lg" href={href({ name: 'report-file' })}>
		<FileArchiveIcon />{m.page_report_file()}
	</Button>
</PageHeader>

<div class="mb-4 flex flex-wrap gap-3">
	<SearchField
		bind:this={field}
		bind:value={search}
		label={m.log_search()}
		placeholder={m.log_search_all({ count: lines.length })}
		class="min-w-48 flex-1 sm:max-w-sm"
	/>
	<Switcher bind:value={level} label={m.log_show()} options={LEVELS} />
</div>

<!-- Upside down: so it stays at the newest line, and keeps its place for whoever scrolls up. -->
<!-- With the focus, so that the arrow keys scroll it. -->
<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
<ol
	aria-label={m.page_log()}
	tabindex="0"
	class="flex h-[65dvh] flex-col-reverse overflow-y-auto panel p-3 font-mono text-xs leading-relaxed"
>
	{#each shown as line (line)}
		<li class="flex gap-3">
			<time class="shrink-0 text-muted-foreground" datetime={line.time}>
				{timeOfDay(new Date(line.time))}
			</time>
			<span
				class={[
					'min-w-0 break-words whitespace-pre-wrap',
					isError(line) && 'text-destructive',
					line.level === 'warning' && 'text-primary-strong'
				]}
			>
				{#if line.level !== 'info'}<span class="sr-only">
						{isError(line) ? m.log_level_error() : m.log_level_warning()}
					</span>{/if}<span translate="no">{line.text}</span>
				<span translate="no" class="text-muted-foreground">{line.source}</span>
			</span>
		</li>
	{:else}
		<li class="m-auto font-sans text-sm text-muted-foreground">
			{#if lines.length === 0}
				{m.log_nothing()}
			{:else}
				<NoMatch text={search ? m.log_no_match({ search }) : m.log_no_problems()} {showAll} />
			{/if}
		</li>
	{/each}
</ol>

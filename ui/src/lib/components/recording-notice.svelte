<!-- While LedFx records a problem for a report file: says so on every page, with the way back. -->
<script lang="ts">
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo, router } from '$lib/router.svelte';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import ByItself from './by-itself.svelte';
	import RunningTime from './running-time.svelte';

	const ledfx = useLedFx();
	/** The page of the report file has it all. */
	const shows = $derived(ledfx.problem.isRunning && router.current.name !== 'report-file');
	let line = $state<ByItself>();

	export const settle = () => line?.settle();

	function finish() {
		goTo({ name: 'report-file' });
		void attempt(m.report_file_not_made(), () => ledfx.problem.stopAndSave());
	}
</script>

<ByItself
	bind:this={line}
	when={shows}
	says={m.recording_notice()}
	stays
	action={{ label: m.report_file_stop(), onClick: finish }}
>
	<div class="flex flex-wrap items-center justify-center gap-x-4 gap-y-2 bg-accent banner">
		<p class="flex items-center gap-2">
			<span class="size-2.5 rounded-full bg-destructive" aria-hidden="true"></span>
			{m.recording_notice()}
			<RunningTime progress={ledfx.problem.time} />
		</p>
		<Button size="sm" variant="outline" onclick={finish}>{m.report_file_stop()}</Button>
	</div>
</ByItself>

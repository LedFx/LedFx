<!-- Why a light is slow: in a message first, and in its place on the next visit. The numbers are for whoever turned on the effect's diagnostics. -->
<script module lang="ts">
	import { SvelteMap, SvelteSet } from 'svelte/reactivity';
	import type { FrameRate, VirtualId } from '$lib/api/types';
	import { adviceFor, steady, type Cause, type Held } from '$lib/frame-advice';

	/** Why each light was slow when it was last on the page. */
	const known = new SvelteMap<VirtualId, Cause>();
	/** The lights and causes whose message somebody closed, until the page loads again. */
	const closed = new SvelteSet<string>();
</script>

<script lang="ts">
	import { untrack } from 'svelte';
	import { docsUrl } from '$lib/docs';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import ByItself from './by-itself.svelte';
	import OutsideLink from './outside-link.svelte';

	let { light }: { light: VirtualId } = $props();
	const ledfx = useLedFx();

	/** It comes about once a second: after this long it has stopped. */
	const STOPPED_MS = 3000;
	let rate = $state.raw<FrameRate>();
	const cause = untrack(() => known.get(light));
	let held = $state.raw<Held>({ shown: cause, next: cause, since: performance.now() });

	$effect(() => {
		let timer: ReturnType<typeof setTimeout> | undefined;
		const forget = () => {
			clearTimeout(timer);
			rate = undefined;
			held = { since: 0 };
		};
		timer = setTimeout(forget, STOPPED_MS);
		const stop = ledfx.onFrameRate(light, (next) => {
			rate = next;
			held = steady(held, adviceFor(next), performance.now());
			if (held.shown) known.set(light, held.shown);
			else known.delete(light);
			clearTimeout(timer);
			timer = setTimeout(forget, STOPPED_MS);
		});
		return () => {
			stop();
			forget();
		};
	});

	const showsNumbers = $derived(ledfx.virtual(light)?.effect?.config.diag === true);
	/** None shows more than it is sent: WLED counts too many when the frames reach it unevenly. */
	const devices = $derived.by(() => {
		if (!rate) return [];
		const { fps: drawn, devices } = rate;
		return devices.map(({ fps, sentFps, signal }) => ({
			fps: fps === null ? null : Math.min(fps, sentFps ?? drawn),
			signal
		}));
	});
	/** The lowest that its devices say: it is as good as the worst. */
	const lowest = (key: 'fps' | 'signal') => {
		const known = devices.flatMap((device) => device[key] ?? []);
		return known.length > 0 ? Math.min(...known) : undefined;
	};
	const shownFps = $derived(lowest('fps'));
	const signal = $derived(lowest('signal'));

	const ADVICE: Record<Cause, { text: () => string; page: string }> = {
		effect: {
			text: m.frame_rate_advice_effect,
			page: 'troubleshoot/network.html#underpowered-host'
		},
		others: {
			text: m.frame_rate_advice_others,
			page: 'troubleshoot/network.html#busy-with-others'
		},
		sleep: {
			text: m.frame_rate_advice_sleep,
			page: 'troubleshoot/network.html#general-network-health'
		},
		wifi: {
			text: m.frame_rate_advice_wifi,
			page: 'troubleshoot/network.html#general-network-health'
		},
		light: {
			text: m.frame_rate_advice_light,
			page: 'howto/how_many_leds.html#wled-and-pixel-counts'
		}
	};
	const closing = $derived(`${light}/${held.shown}`);
	const advice = $derived(held.shown && !closed.has(closing) ? ADVICE[held.shown] : undefined);
</script>

{#if showsNumbers}
	<!-- Its room is there before the first numbers. -->
	<dl
		class="mt-3 flex min-h-5 flex-wrap gap-x-6 gap-y-1 text-sm tabular-nums"
		aria-label={m.frame_rate_label()}
	>
		{#snippet fact(name: string, value: string)}
			<div class="flex gap-1.5">
				<dt class="text-muted-foreground">{name}</dt>
				<dd>{value}</dd>
			</div>
		{/snippet}
		{#if rate}
			{@render fact(m.frame_rate_draws(), m.frame_rate_per_second({ fps: Math.round(rate.fps) }))}
			{@render fact(m.frame_rate_takes(), m.frame_rate_ms({ ms: rate.drawMs.toFixed(1) }))}
		{/if}
		{#if shownFps !== undefined}
			{@render fact(m.frame_rate_shows(), m.frame_rate_per_second({ fps: Math.round(shownFps) }))}
		{/if}
		{#if signal !== undefined}
			{@render fact(m.frame_rate_signal(), m.shared_percent({ number: signal }))}
		{/if}
	</dl>
{/if}
<div role="status">
	<ByItself
		when={!!advice}
		says={advice?.text()}
		stays
		action={{
			label: m.frame_rate_what_to_do(),
			onClick: () => window.open(docsUrl(ledfx.system, advice!.page), '_blank', 'noreferrer')
		}}
		onclose={() => closed.add(closing)}
	>
		<p class="mt-2 text-sm">
			{advice?.text()}
			<OutsideLink href={docsUrl(ledfx.system, advice!.page)}>
				{m.frame_rate_what_to_do()}
			</OutsideLink>
		</p>
	</ByItself>
</div>

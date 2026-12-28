<!-- Why a light is slow, with the numbers. While all is well only for whoever turned on the effect's diagnostics. -->
<script lang="ts">
	import type { FrameRate, VirtualId } from '$lib/api/types';
	import { docsUrl } from '$lib/docs';
	import { adviceFor, steady, type Cause, type Held } from '$lib/frame-advice';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import OutsideLink from './outside-link.svelte';

	let { light }: { light: VirtualId } = $props();
	const ledfx = useLedFx();

	/** It comes about once a second: after this long it has stopped. */
	const STOPPED_MS = 3000;
	let rate = $state.raw<FrameRate>();
	let held = $state.raw<Held>({ since: 0 });

	$effect(() => {
		let timer: ReturnType<typeof setTimeout> | undefined;
		const forget = () => {
			clearTimeout(timer);
			rate = undefined;
			held = { since: 0 };
		};
		const stop = ledfx.onFrameRate(light, (next) => {
			rate = next;
			held = steady(held, adviceFor(next), performance.now());
			clearTimeout(timer);
			timer = setTimeout(forget, STOPPED_MS);
		});
		return () => {
			stop();
			forget();
		};
	});

	const showsNumbers = $derived(
		held.shown !== undefined || ledfx.virtual(light)?.effect?.config.diag === true
	);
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
			page: 'howto/tips.html#wled-and-pixel-counts'
		}
	};
</script>

{#if rate && showsNumbers}
	<dl
		class="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-sm tabular-nums"
		aria-label={m.frame_rate_label()}
	>
		{#snippet fact(name: string, value: string)}
			<div class="flex gap-1.5">
				<dt class="text-muted-foreground">{name}</dt>
				<dd>{value}</dd>
			</div>
		{/snippet}
		{@render fact(m.frame_rate_draws(), m.frame_rate_per_second({ fps: Math.round(rate.fps) }))}
		{@render fact(m.frame_rate_takes(), m.frame_rate_ms({ ms: rate.drawMs.toFixed(1) }))}
		{#if shownFps !== undefined}
			{@render fact(m.frame_rate_shows(), m.frame_rate_per_second({ fps: Math.round(shownFps) }))}
		{/if}
		{#if signal !== undefined}
			{@render fact(m.frame_rate_signal(), m.shared_percent({ number: signal }))}
		{/if}
	</dl>
{/if}
<!-- There before it says anything, so that a screen reader hears it. -->
<p class="text-sm" role="status">
	{#if held.shown}
		{ADVICE[held.shown].text()}
		<OutsideLink href={docsUrl(ledfx.system, ADVICE[held.shown].page)}>
			{m.frame_rate_what_to_do()}
		</OutsideLink>
	{/if}
</p>

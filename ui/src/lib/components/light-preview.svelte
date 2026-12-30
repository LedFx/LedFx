<!-- The live picture of a light, or of a part that its effect runs itself. -->
<script module lang="ts">
	/** What somebody tries out, and a pad's color, show also on a light that has no effect. */
	export const isLit = (light: Virtual) =>
		light.active || !!light.draft || (!light.effect && light.color_override !== null);
</script>

<script lang="ts">
	import type { ComponentProps } from 'svelte';
	import { GAP, type Virtual } from '$lib/api/types';
	import { lengthOf, pathOver, rowsOf } from '$lib/layout/layout';
	import { m } from '$lib/paraglide/messages.js';
	import type { Part } from '$lib/parts';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import LivePicture from './live-picture.svelte';

	interface Props extends Pick<
		ComponentProps<typeof LivePicture>,
		'large' | 'low' | 'full' | 'small'
	> {
		light: Virtual;
		part?: Pick<Part, 'key' | 'label'>;
	}
	let { light, part, ...size }: Props = $props();
	const ledfx = useLedFx();

	const id = $derived(light.id);
	const key = $derived(part?.key);
	const of = $derived({ light: id, part: key });

	/** LedFx sends what the effect draws, also where there is no LED. */
	const gaps = $derived.by(() => {
		const { segments, config, pixel_count: count } = light;
		if (config.mapping === 'copy' || !segments.some(({ device_id }) => device_id === GAP)) return;
		const isGap = segments.flatMap((segment) =>
			Array<boolean>(lengthOf(segment)).fill(segment.device_id === GAP)
		);
		const down = rowsOf(light);
		const across = Math.floor(count / down);
		return { across, down, path: pathOver({ across, down }, (place) => !!isGap[place]) };
	});
</script>

<!--
	LedFx sends what a light shows also while it is paused, but not of one that hasn't shown anything yet.
	Another light begins anew: while the previews are paused, the last picture would stay.
-->
{#key of}
	<LivePicture
		{of}
		label={m.light_preview_label({ name: part?.label ?? light.name })}
		pixels={light.pixel_count}
		rows={rowsOf(light)}
		off={isLit(light) ? undefined : m.shared_off()}
		waiting={ledfx.paused ? m.light_preview_ledfx_paused() : undefined}
		{gaps}
		{...size}
	/>
{/key}

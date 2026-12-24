<!-- How the wire goes through a block, chosen from pictures. -->
<script lang="ts">
	import { CORNER_NAMES } from '$lib/layout/corner-names';
	import { CORNERS, isLine, isUseful, sampleOf, type Block, type Wiring } from '$lib/layout/layout';
	import { m } from '$lib/paraglide/messages.js';
	import Choice from '../choice.svelte';
	import WiringPicture from './wiring-picture.svelte';

	let {
		block,
		onchange
	}: { block: Pick<Block, 'across' | 'down' | 'wiring'>; onchange: (wiring: Wiring) => void } =
		$props();

	const wiring = $derived(block.wiring);
	const line = $derived(isLine(block));
	const sample = $derived(sampleOf(block));

	const corners = $derived(
		CORNERS.map((corner): Wiring => ({ ...wiring, corner }))
			.map((value): Wiring =>
				line ? { ...value, along: block.down === 1 ? 'rows' : 'columns', zigzag: false } : value
			)
			.filter((value) => isUseful(value, block))
			.map((value) => ({
				value,
				label: !line
					? CORNER_NAMES[value.corner]()
					: value.corner === 'top-left'
						? block.down === 1
							? m.wiring_choice_left()
							: m.wiring_choice_top()
						: block.down === 1
							? m.wiring_choice_right()
							: m.wiring_choice_bottom()
			}))
	);
	const ways = $derived([
		{ value: { ...wiring, along: 'rows' as const }, label: m.wiring_choice_rows() },
		{ value: { ...wiring, along: 'columns' as const }, label: m.wiring_choice_columns() }
	]);
	const turns = $derived([
		{ value: { ...wiring, zigzag: false }, label: m.wiring_choice_same_side() },
		{ value: { ...wiring, zigzag: true }, label: m.wiring_choice_zigzag() }
	]);
	const isChosen = (value: Wiring) =>
		value.corner === wiring.corner &&
		(line || (value.along === wiring.along && value.zigzag === wiring.zigzag));
</script>

{#snippet picture(value: Wiring)}
	<WiringPicture wiring={value} {...sample} class={line ? 'max-h-16 w-full' : 'w-full'} />
{/snippet}

<div class="grid gap-4">
	<Choice
		legend={m.wiring_choice_first()}
		options={corners}
		{isChosen}
		onchoose={onchange}
		{picture}
		class={line ? 'grid-cols-2' : 'grid-cols-4'}
	/>
	{#if !line}
		<Choice
			legend={m.wiring_choice_way()}
			options={ways}
			{isChosen}
			onchoose={onchange}
			{picture}
			class="grid-cols-2"
		/>
		<Choice
			legend={m.wiring_choice_next_line()}
			options={turns}
			{isChosen}
			onchoose={onchange}
			{picture}
			class="grid-cols-2"
		/>
	{/if}
</div>

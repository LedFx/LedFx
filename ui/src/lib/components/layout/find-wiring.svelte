<!--
	Finds how the wire goes through a block: some of its LEDs shine, and whoever sees them says where.
	Three answers are enough for every wiring there is.
-->
<script lang="ts">
	import { onMount } from 'svelte';
	import { CORNERS, isLine, isUseful, sampleOf, type Block, type Wiring } from '$lib/layout/layout';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import type { LedPointer } from '$lib/state/led-pointer.svelte';
	import Choice from '../choice.svelte';
	import WiringPicture from './wiring-picture.svelte';

	interface Props {
		block: Block;
		pointer: LedPointer;
		onfound: (wiring: Wiring) => void;
		oncancel: () => void;
	}
	let { block, pointer, onfound, oncancel }: Props = $props();

	/** What is known so far. */
	let corner = $state<Wiring['corner']>();
	let along = $state<Wiring['along']>();

	const line = $derived(isLine(block));
	const direction = $derived<Wiring['along']>(block.down === 1 ? 'rows' : 'columns');
	/** As many in a line as fit in both directions. */
	const inBoth = $derived(Math.min(block.across, block.down));

	const show = (from: number, count = 1) =>
		pointer.showAlone({
			device_id: block.device,
			start: block.first + from,
			end: block.first + from + count - 1,
			invert: false
		});
	// However it ends: the LEDs show again what they showed before.
	onMount(() => {
		const wasOn = pointer.on;
		return () => {
			pointer.show(undefined);
			pointer.on = wasOn;
		};
	});
	$effect(() => {
		pointer.on = true;
		if (!corner) show(0);
		else if (!along) show(0, inBoth);
		else show(along === 'rows' ? block.across : block.down);
	});

	const small = $derived(line ? sampleOf(block) : { across: 4, down: 4 });
	const AT_CORNER = {
		'top-left': m.find_wiring_at_top_left,
		'top-right': m.find_wiring_at_top_right,
		'bottom-left': m.find_wiring_at_bottom_left,
		'bottom-right': m.find_wiring_at_bottom_right
	};
	/** A line has two ends: its top left is one of them. */
	function nameOf(each: Wiring['corner']) {
		if (!line) return AT_CORNER[each]();
		const isStart = each === 'top-left';
		if (block.down === 1) return isStart ? m.find_wiring_at_left() : m.find_wiring_at_right();
		return isStart ? m.find_wiring_at_top() : m.find_wiring_at_bottom();
	}

	interface Answer {
		label: string;
		value: { wiring: Wiring; lit: number[]; answer: () => void };
	}
	const question = $derived.by((): { text: string; options: Answer[] } => {
		if (!corner) {
			return {
				text: m.find_wiring_first_question(),
				options: CORNERS.map((each): Wiring => ({
					corner: each,
					along: line ? direction : 'rows',
					zigzag: false
				}))
					.filter((wiring) => isUseful(wiring, block))
					.map((wiring) => ({
						label: nameOf(wiring.corner),
						value: {
							wiring,
							lit: [0],
							answer: () => {
								if (line) onfound(wiring);
								else corner = wiring.corner;
							}
						}
					}))
			};
		}
		const known = { corner, along: 'rows' as const, zigzag: false };
		if (!along) {
			const lit = [0, 1, 2, 3];
			return {
				text: m.find_wiring_line_question(),
				options: [
					{
						label: m.find_wiring_across(),
						value: { wiring: known, lit, answer: () => (along = 'rows') }
					},
					{
						label: m.find_wiring_up_or_down(),
						value: {
							wiring: { ...known, along: 'columns' },
							lit,
							answer: () => (along = 'columns')
						}
					}
				]
			};
		}
		const way = along;
		return {
			text: m.find_wiring_next_question(),
			options: [false, true].map((zigzag) => {
				const wiring: Wiring = { corner: known.corner, along: way, zigzag };
				return {
					label: zigzag ? m.find_wiring_other_end() : m.find_wiring_beside(),
					value: { wiring, lit: [4], answer: () => onfound(wiring) }
				};
			})
		};
	});
	const step = $derived(!corner ? 1 : !along ? 2 : 3);
</script>

<section aria-label={m.find_wiring_label()} class="grid gap-4">
	<div>
		<p class="text-xs text-muted-foreground">
			{m.find_wiring_step({ step, steps: line ? 1 : 3 })}
		</p>
		<p class="mt-1 text-sm text-muted-foreground">{m.find_wiring_look()}</p>
	</div>
	<div aria-live="polite">
		{#key step}
			<Choice
				legend={question.text}
				options={question.options}
				onchoose={({ answer }) => answer()}
				class="grid-cols-2"
			>
				{#snippet picture({ wiring, lit })}
					<WiringPicture
						{wiring}
						{lit}
						{...small}
						hideWire
						class={line ? 'max-h-24 w-full' : 'w-full'}
					/>
				{/snippet}
			</Choice>
		{/key}
	</div>
	<p class="text-sm text-muted-foreground">
		{#if step === 1}
			{m.find_wiring_nothing_white()}
		{:else}
			{m.find_wiring_neither()}
		{/if}
	</p>
	<div class="flex gap-2">
		{#if step > 1}
			<Button
				variant="outline"
				onclick={() => {
					if (along) along = undefined;
					else corner = undefined;
				}}
			>
				{m.find_wiring_back()}
			</Button>
		{/if}
		<Button variant="ghost" onclick={oncancel}>{m.action_cancel()}</Button>
	</div>
</section>

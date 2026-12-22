<!-- The device that is chosen in the picture: its size, its place, and how its wire goes. -->
<script lang="ts">
	import FrameIcon from '@lucide/svelte/icons/frame';
	import RotateIcon from '@lucide/svelte/icons/rotate-cw';
	import SearchIcon from '@lucide/svelte/icons/scan-search';
	import TrashIcon from '@lucide/svelte/icons/trash-2';
	import IconButton from '$lib/components/icon-button.svelte';
	import NumberInput from '$lib/components/schema-form/number-input.svelte';
	import { Button } from '$lib/components/ui/button';
	import { Label } from '$lib/components/ui/label';
	import { resize, turn } from '$lib/layout/change';
	import { isLine, ledsOf, type Block } from '$lib/layout/layout';
	import { m } from '$lib/paraglide/messages.js';
	import type { LedPointer } from '$lib/state/led-pointer.svelte';
	import AroundDialog from './around-dialog.svelte';
	import FindWiring from './find-wiring.svelte';
	import WiringChoice from './wiring-choice.svelte';

	interface Props {
		name: string;
		block: Block;
		/** How many LEDs its device has. */
		count: number | undefined;
		pointer: LedPointer;
		onchange: (block: Block) => void;
		/** Puts others in its place, or none. */
		onreplace: (blocks: Block[]) => void;
		/** Starts it again as if it was new. */
		onrestart: () => void;
	}
	let { name, block, count, pointer, onchange, onreplace, onrestart }: Props = $props();
	const uid = $props.id();

	let isFinding = $state(false);
	let isAround = $state(false);

	const { leds, next } = $derived(ledsOf(block, count));
	const lit = $derived(leds.filter((led) => led !== undefined).length);
	const beyond = $derived(block.drawn ? 0 : leds.length - lit - Object.keys(block.marks).length);

	/** With a side longer than all its LEDs in a row, most of it would be empty. */
	const side = (length: number, now: number) => Math.min(length, Math.max(count ?? Infinity, now));
	const whole = (value: number | null, least: number) =>
		Math.max(least, Math.round(value ?? least));
	const FIELDS = $derived([
		{
			key: 'across',
			label: m.layout_block_across(),
			value: block.across,
			set: (across: number) =>
				onchange(resize(block, { across: side(across, block.across) }, count))
		},
		{
			key: 'down',
			label: m.layout_block_down(),
			value: block.down,
			set: (down: number) => onchange(resize(block, { down: side(down, block.down) }, count))
		},
		{
			key: 'column',
			label: m.layout_block_column(),
			value: block.x + 1,
			set: (column: number) => onchange({ ...block, x: column - 1 })
		},
		{
			key: 'row',
			label: m.layout_block_row(),
			value: block.y + 1,
			set: (row: number) => onchange({ ...block, y: row - 1 })
		},
		{
			key: 'first',
			label: m.shared_first_led(),
			value: block.first + 1,
			set: (first: number) => onchange({ ...block, first: Math.min(first, count ?? Infinity) - 1 })
		}
	]);
	const shown = $derived(
		block.drawn ? FIELDS.filter(({ key }) => key === 'column' || key === 'row') : FIELDS
	);
</script>

{#if isFinding}
	<h2 class="mb-4 truncate font-semibold">{name}</h2>
	<FindWiring
		{block}
		{pointer}
		onfound={(wiring) => {
			isFinding = false;
			onchange({ ...block, wiring, marks: {} });
		}}
		oncancel={() => (isFinding = false)}
	/>
{:else}
	<div class="mb-4 flex items-center gap-1">
		<h2 class="min-w-0 flex-1 truncate font-semibold">{name}</h2>
		<IconButton
			label={m.layout_block_turn()}
			icon={RotateIcon}
			onclick={() => onchange(turn(block))}
		/>
		<IconButton
			label={m.layout_block_take_out({ name })}
			title={m.layout_block_take_it_out()}
			icon={TrashIcon}
			onclick={() => onreplace([])}
		/>
	</div>

	<div class="grid grid-cols-2 gap-x-4 gap-y-3">
		{#each shown as { key, label, value, set } (key)}
			<div class="flex items-center justify-between gap-2">
				<Label for="{uid}-{key}" class="font-normal">{label}</Label>
				<NumberInput
					id="{uid}-{key}"
					class="w-18"
					min={1}
					step={1}
					{value}
					onchange={(entered) => set(whole(entered, 1))}
				/>
			</div>
		{/each}
	</div>
	<p class="mt-3 text-sm text-muted-foreground" role="status">
		{#if count === undefined}
			{m.layout_block_missing()}
		{:else if block.drawn}
			{m.layout_block_drawn({ lit, count })}
		{:else}
			{m.layout_block_range({ first: block.first + 1, next, count })}
			{#if beyond > 0}
				{m.layout_block_left_over({ count: beyond })}
			{/if}
		{/if}
	</p>

	<div class="mt-4 grid gap-4 border-t pt-4">
		{#if block.drawn}
			<p class="text-sm text-muted-foreground">
				{m.layout_block_no_wiring()}
			</p>
			<Button variant="outline" class="w-fit" onclick={onrestart}>
				{m.layout_block_start_again()}
			</Button>
		{:else}
			<div class="grid gap-2">
				<Button
					variant="outline"
					class="w-fit"
					disabled={count === undefined}
					onclick={() => (isFinding = true)}
				>
					<SearchIcon />{m.layout_block_find()}
				</Button>
				<p class="text-sm text-muted-foreground">
					{m.layout_block_find_about()}
				</p>
			</div>
			<WiringChoice {block} onchange={(wiring) => onchange({ ...block, wiring })} />
			{#if isLine(block)}
				<Button variant="ghost" class="-ml-2 w-fit" onclick={() => (isAround = true)}>
					<FrameIcon />{m.layout_block_around()}
				</Button>
				<AroundDialog
					bind:open={isAround}
					{block}
					count={(count ?? leds.length) - block.first}
					ondone={(blocks) =>
						onreplace(
							blocks.map((each) => ({ ...each, x: each.x + block.x, y: each.y + block.y }))
						)}
				/>
			{/if}
		{/if}
	</div>
{/if}

<!-- Colours on a bar: drag them, click the bar for a new one. Every change is reported at once. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import Trash2Icon from '@lucide/svelte/icons/trash-2';
	import { untrack } from 'svelte';
	import {
		colorAt,
		formatGradient,
		parseGradient,
		widestGap,
		type Stop
	} from '$lib/schema/gradient';
	import IconButton from '../icon-button.svelte';
	import NumberInput from './number-input.svelte';
	import PictureColours from './picture-colours.svelte';

	/** css: where to start. */
	let { css, onchange }: { css: string; onchange: (css: string) => void } = $props();

	const START: Stop[] = [
		{ color: '#ff0000', at: 0 },
		{ color: '#0000ff', at: 100 }
	];
	const stopsOf = (css: string) =>
		(parseGradient(css) ?? START).map((stop, key) => ({ ...stop, key }));
	let stops = $state(untrack(() => stopsOf(css)));
	let selected = $state(0);
	const current = $derived(stops.find(({ key }) => key === selected) ?? stops[0]!);
	const place = $derived(stops.toSorted((a, b) => a.at - b.at).indexOf(current) + 1);

	const report = () => onchange(formatGradient(stops));
	function change(stop: Stop, changes: Partial<Stop>) {
		Object.assign(stop, changes);
		report();
	}
	function add(at: number) {
		selected = Math.max(...stops.map(({ key }) => key)) + 1;
		stops.push({ color: colorAt(stops, at), at, key: selected });
		report();
	}
	function remove() {
		stops = stops.filter((stop) => stop !== current);
		selected = stops[0]!.key;
		report();
	}
	function startFrom(css: string) {
		stops = stopsOf(css);
		selected = 0;
		report();
	}
	function addWhere({ clientX, currentTarget }: MouseEvent & { currentTarget: HTMLElement }) {
		const { left, width } = currentTarget.getBoundingClientRect();
		add(Math.round(Math.min(1, Math.max(0, (clientX - left) / width)) * 100));
	}
</script>

<div role="group" aria-label={m.gradient_editor_label()} class="grid gap-3">
	<div class="relative h-9">
		<!-- As much shorter as a handle is wide, so that a handle stands on its colour. -->
		<button
			type="button"
			tabindex="-1"
			aria-label={m.gradient_editor_add_here()}
			class="absolute inset-x-2 inset-y-1 cursor-copy rounded-sm inset-ring inset-ring-foreground/15"
			style:background={formatGradient(stops)}
			onclick={addWhere}
		></button>
		{#each stops as stop (stop.key)}
			<input
				type="range"
				min="0"
				max="100"
				step="1"
				value={stop.at}
				aria-label={m.gradient_editor_place({ color: stop.color })}
				class={['stop', stop === current && 'selected z-10']}
				style:--stop={stop.color}
				onfocus={() => (selected = stop.key)}
				onpointerdown={() => (selected = stop.key)}
				oninput={(event) => change(stop, { at: event.currentTarget.valueAsNumber })}
			/>
		{/each}
	</div>
	<div class="flex items-center gap-2">
		<input
			type="color"
			value={current.color}
			aria-label={m.gradient_editor_colour({ number: place })}
			class="h-8 min-w-0 flex-1 cursor-pointer rounded-md"
			oninput={(event) => change(current, { color: event.currentTarget.value })}
		/>
		<NumberInput
			aria-label={m.gradient_editor_percent({ number: place })}
			value={current.at}
			min={0}
			max={100}
			step={1}
			class="w-16"
			onchange={(at) => change(current, { at: Math.min(100, Math.max(0, at ?? 0)) })}
		/>
		<IconButton
			label={m.gradient_editor_remove({ number: place })}
			title={m.gradient_editor_remove_this()}
			icon={Trash2Icon}
			disabled={stops.length < 3}
			onclick={remove}
		/>
		<IconButton
			label={m.gradient_editor_add()}
			icon={PlusIcon}
			onclick={() => add(widestGap(stops))}
		/>
	</div>
	<PictureColours onchange={startFrom} />
</div>

<style>
	/* Only the handles of the ranges can be touched: they lie on top of each other. */
	.stop {
		position: absolute;
		inset: 0;
		width: 100%;
		appearance: none;
		background: none;
		pointer-events: none;
		outline: none;
	}
	.stop::-webkit-slider-thumb {
		appearance: none;
		width: 1rem;
		height: 2.25rem;
		border: 2px solid white;
		border-radius: 0.375rem;
		background: var(--stop);
		box-shadow: 0 0 0 1px rgb(0 0 0 / 0.5);
		cursor: grab;
		pointer-events: auto;
	}
	.stop::-moz-range-thumb {
		box-sizing: border-box;
		width: 1rem;
		height: 2.25rem;
		border: 2px solid white;
		border-radius: 0.375rem;
		background: var(--stop);
		box-shadow: 0 0 0 1px rgb(0 0 0 / 0.5);
		cursor: grab;
		pointer-events: auto;
	}
	.stop::-moz-range-track {
		background: none;
	}
	.selected::-webkit-slider-thumb {
		border-color: var(--primary);
	}
	.selected::-moz-range-thumb {
		border-color: var(--primary);
	}
	.stop:focus-visible::-webkit-slider-thumb {
		box-shadow: 0 0 0 3px var(--ring);
	}
	.stop:focus-visible::-moz-range-thumb {
		box-shadow: 0 0 0 3px var(--ring);
	}
</style>

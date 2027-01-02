<!--
	The stack, the top layer first. A layer moves by its handle: dragged with a mouse or a finger, or
	with the arrow keys. Its menu does the same for whoever finds neither.
-->
<script lang="ts">
	import EllipsisIcon from '@lucide/svelte/icons/ellipsis';
	import EyeIcon from '@lucide/svelte/icons/eye';
	import EyeOffIcon from '@lucide/svelte/icons/eye-off';
	import GripIcon from '@lucide/svelte/icons/grip-vertical';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import TriangleIcon from '@lucide/svelte/icons/triangle-alert';
	import { tick } from 'svelte';
	import type { Layer } from '$lib/builder/look';
	import { Button } from '$lib/components/ui/button';
	import * as DropdownMenu from '$lib/components/ui/dropdown-menu';
	import { m } from '$lib/paraglide/messages.js';
	import { dropIndex } from './stack';
	import type { NodeType } from './types';

	interface Props {
		layers: readonly Layer[];
		/** Of the layers, by their keys. */
		names: ReadonlyMap<string, string>;
		types: readonly NodeType[];
		selected?: string;
		/** The keys of layers that LedFx refused something of. */
		refused?: ReadonlySet<string>;
		onselect: (key: string) => void;
		onhide: (key: string, hidden: boolean) => void;
		/** by: below 0 is up. */
		onmove: (key: string, by: number) => void;
		onadd: (type: string) => void;
		onduplicate: (key: string) => void;
		onrename: (key: string) => void;
		/** name is what to call it in a message that offers undo. */
		onremove: (key: string, name: string) => void;
	}
	let {
		layers,
		names,
		types,
		selected,
		refused,
		onselect,
		onhide,
		onmove,
		onadd,
		onduplicate,
		onrename,
		onremove
	}: Props = $props();
	const uid = $props.id();

	const nameOf = (key: string) => names.get(key) ?? m.stack_layer();

	let list = $state<HTMLOListElement>();
	let addButton = $state<HTMLElement | null>(null);
	/** Where the focus goes when a menu closes. */
	let after: [string | undefined, 'name' | 'menu'] | undefined;
	/** A dialog opens, and takes the focus. */
	let leaving = false;
	/** Read out once after a move. */
	let said = $state('');

	/** Focus moves with a row, and to its neighbour when it goes. */
	async function focus(key: string | undefined, part: 'handle' | 'name' | 'menu') {
		await tick();
		const row = key && list?.querySelector(`[data-key="${CSS.escape(key)}"]`);
		if (row) row.querySelector<HTMLElement>(`[data-part="${part}"]`)?.focus();
		else addButton?.focus();
	}

	async function move(key: string, to: number, part: 'handle' | 'menu') {
		const from = layers.findIndex((layer) => layer.key === key);
		const place = Math.min(Math.max(to, 0), layers.length - 1);
		if (place === from) return;
		if (part === 'menu') after = [key, part];
		said = m.layer_list_moved({ name: nameOf(key), place: place + 1, count: layers.length });
		onmove(key, place - from);
		await focus(key, part);
	}

	function remove(key: string) {
		const at = layers.findIndex((layer) => layer.key === key);
		after = [(layers[at + 1] ?? layers[at - 1])?.key, 'name'];
		onremove(key, nameOf(key));
		void focus(...after);
	}

	// A drag: the row follows the pointer, and the others make room. Nothing changes until it is let go.
	let drag = $state.raw<{
		key: string;
		from: number;
		to: number;
		start: number;
		moved: number;
		middles: number[];
		height: number;
	}>();

	const toggles = (layer: Layer) =>
		(layer.hidden ? m.layer_list_show : m.layer_list_hide)({ name: nameOf(layer.key) });

	function lift(event: PointerEvent, key: string, from: number) {
		if (event.button !== 0) return;
		const rows = [...list!.children].map((row) => row.getBoundingClientRect());
		(event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
		drag = {
			key,
			from,
			to: from,
			start: event.clientY,
			moved: 0,
			middles: rows.map(({ top, height }) => top + height / 2),
			height: rows[from]!.height
		};
	}
	function carry(event: PointerEvent) {
		if (!drag) return;
		const moved = event.clientY - drag.start;
		const to = dropIndex(drag.middles, drag.from, drag.middles[drag.from]! + moved);
		drag = { ...drag, moved, to };
	}
	function drop() {
		if (!drag) return;
		const { key, to } = drag;
		drag = undefined;
		void move(key, to, 'handle');
	}

	function shift(at: number): number {
		if (!drag) return 0;
		if (at === drag.from) return drag.moved;
		if (at > drag.from && at <= drag.to) return -drag.height;
		if (at < drag.from && at >= drag.to) return drag.height;
		return 0;
	}

	function keys(event: KeyboardEvent, key: string, at: number) {
		if (event.key === 'Escape') drag = undefined;
		const to = {
			ArrowUp: at - 1,
			ArrowDown: at + 1,
			Home: 0,
			End: layers.length - 1
		}[event.key];
		if (to === undefined) return;
		event.preventDefault();
		void move(key, to, 'handle');
	}
</script>

<section aria-labelledby="{uid}-title" class="grid gap-2">
	<div class="flex items-center justify-between gap-2">
		<h2 id="{uid}-title" class="font-semibold">
			{m.layer_list_title()}
			<span class="text-sm font-normal text-muted-foreground tabular-nums">
				{layers.length}
			</span>
		</h2>
		<DropdownMenu.Root>
			<DropdownMenu.Trigger>
				{#snippet child({ props })}
					<Button {...props} bind:ref={addButton} variant="outline" class="h-10 md:h-8">
						<PlusIcon />{m.layer_list_add()}
					</Button>
				{/snippet}
			</DropdownMenu.Trigger>
			<DropdownMenu.Content align="end" class="max-h-96 w-64">
				{#each types as type (type.id)}
					<DropdownMenu.Item
						class="min-h-10 flex-col items-start gap-0"
						onSelect={() => onadd(type.id)}
					>
						{type.name}
						{#if type.help}<span class="text-xs text-muted-foreground">{type.help}</span>{/if}
					</DropdownMenu.Item>
				{/each}
			</DropdownMenu.Content>
		</DropdownMenu.Root>
	</div>

	<p id="{uid}-how" class="sr-only">{m.layer_list_how()}</p>
	<p role="status" class="sr-only">{said}</p>

	<ol bind:this={list} class="grid">
		{#each layers as layer, at (layer.key)}
			<li
				data-key={layer.key}
				aria-label={nameOf(layer.key)}
				class={[
					'relative flex items-center gap-0.5 rounded-lg border py-0.5',
					drag?.key === layer.key
						? 'z-10 border-ring bg-card shadow-lg'
						: [
								selected === layer.key ? 'border-primary bg-card' : 'border-transparent',
								drag && 'transition-transform'
							]
				]}
				style:transform={drag ? `translateY(${shift(at)}px)` : undefined}
			>
				<button
					type="button"
					data-part="handle"
					aria-label={m.layer_list_move({ name: nameOf(layer.key) })}
					aria-describedby="{uid}-how"
					class="grid size-10 shrink-0 cursor-grab touch-none place-content-center rounded-md text-muted-foreground hover:text-foreground active:cursor-grabbing md:w-7"
					onpointerdown={(event) => lift(event, layer.key, at)}
					onpointermove={carry}
					onpointerup={drop}
					onpointercancel={() => (drag = undefined)}
					onkeydown={(event) => keys(event, layer.key, at)}
				>
					<GripIcon class="size-4" aria-hidden="true" />
				</button>
				<Button
					variant="ghost"
					size="icon"
					class="size-10 text-muted-foreground md:size-8"
					aria-label={toggles(layer)}
					title={toggles(layer)}
					onclick={() => onhide(layer.key, !layer.hidden)}
				>
					{#if layer.hidden}<EyeOffIcon />{:else}<EyeIcon />{/if}
				</Button>
				<button
					type="button"
					data-part="name"
					aria-current={selected === layer.key ? 'true' : undefined}
					class="flex min-h-10 min-w-0 flex-1 items-center gap-2.5 rounded-md px-1 text-left text-sm font-medium"
					onclick={() => onselect(layer.key)}
				>
					<span class={['truncate', layer.hidden && 'text-muted-foreground']}>
						{#if layer.hidden}
							<span aria-hidden="true">{nameOf(layer.key)}</span>
							<span class="sr-only">{m.layer_list_hidden({ name: nameOf(layer.key) })}</span>
						{:else}
							{nameOf(layer.key)}
						{/if}
					</span>
					{#if refused?.has(layer.key)}
						<span class="flex shrink-0 items-center gap-1 text-xs text-destructive">
							<TriangleIcon class="size-3.5" aria-hidden="true" />{m.layer_list_problem()}
						</span>
					{/if}
				</button>
				<DropdownMenu.Root>
					<DropdownMenu.Trigger>
						{#snippet child({ props })}
							<Button
								{...props}
								data-part="menu"
								variant="ghost"
								size="icon"
								class="size-10 text-muted-foreground md:size-8"
								aria-label={m.shared_more_for({ name: nameOf(layer.key) })}
							>
								<EllipsisIcon />
							</Button>
						{/snippet}
					</DropdownMenu.Trigger>
					<DropdownMenu.Content
						align="end"
						class="w-40"
						onCloseAutoFocus={(event) => {
							// The row may have moved or gone meanwhile.
							event.preventDefault();
							if (!leaving) void focus(...(after ?? [layer.key, 'menu']));
							after = undefined;
							leaving = false;
						}}
					>
						<DropdownMenu.Item
							class="min-h-10 md:min-h-8"
							disabled={at === 0}
							onSelect={() => void move(layer.key, at - 1, 'menu')}
						>
							{m.layer_list_up()}
						</DropdownMenu.Item>
						<DropdownMenu.Item
							class="min-h-10 md:min-h-8"
							disabled={at === layers.length - 1}
							onSelect={() => void move(layer.key, at + 1, 'menu')}
						>
							{m.layer_list_down()}
						</DropdownMenu.Item>
						<DropdownMenu.Item
							class="min-h-10 md:min-h-8"
							onSelect={() => {
								leaving = true;
								onrename(layer.key);
							}}
						>
							{m.action_rename_more()}
						</DropdownMenu.Item>
						<DropdownMenu.Item class="min-h-10 md:min-h-8" onSelect={() => onduplicate(layer.key)}>
							{m.action_duplicate()}
						</DropdownMenu.Item>
						<DropdownMenu.Item
							class="min-h-10 md:min-h-8"
							variant="destructive"
							onSelect={() => remove(layer.key)}
						>
							{m.action_remove()}
						</DropdownMenu.Item>
					</DropdownMenu.Content>
				</DropdownMenu.Root>
			</li>
		{/each}
	</ol>
	{#if layers.length === 0}
		<p class="rounded-xl border border-dashed px-4 py-8 text-center text-sm text-muted-foreground">
			{m.layer_list_empty()}
		</p>
	{/if}
</section>

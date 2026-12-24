<!-- Where the LEDs of a light are: devices on a picture. What has no LED in it becomes a gap by itself. -->
<script lang="ts">
	import PageSection from '$lib/components/page-section.svelte';
	import { toast } from 'svelte-sonner';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import type { Device, DeviceId, VirtualId } from '$lib/api/types';
	import LayoutBlock from '$lib/components/layout/layout-block.svelte';
	import LayoutPicture, { type Spot } from '$lib/components/layout/layout-picture.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import SaveForm from '$lib/components/save-form.svelte';
	import Switcher from '$lib/components/switcher.svelte';
	import UndoRedo from '$lib/components/undo-redo.svelte';
	import { Button } from '$lib/components/ui/button';
	import * as DropdownMenu from '$lib/components/ui/dropdown-menu';
	import { firstFree, fit, guess, mark, placesBetween } from '$lib/layout/change';
	import {
		ledsOf,
		MOST_SEGMENTS,
		pictureOf,
		sharedLeds,
		segmentsOf,
		type Block
	} from '$lib/layout/layout';
	import { keepFocus } from '$lib/focus';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { LayoutDraft } from '$lib/state/layout-draft.svelte';
	import { LedPointer } from '$lib/state/led-pointer.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { tellSwitchedOff } from '$lib/switched-off';
	import { byName } from '$lib/text';
	import { Submission } from '$lib/state/submission.svelte';
	import NotFoundPage from './not-found-page.svelte';

	let { id }: { id: VirtualId } = $props();
	const ledfx = useLedFx();
	const light = $derived(ledfx.virtual(id));

	const draft = new LayoutDraft(
		() => light!,
		(device) => ledfx.pixelsOf(device)
	);
	const submission = new Submission();

	const layout = $derived(light ? draft.current : { across: 1, down: 1, blocks: [] });
	let chosen = $state<number>();
	/** With one device there is nothing to choose. */
	const selected = $derived(layout.blocks.length === 1 ? 0 : chosen);
	const block = $derived(selected === undefined ? undefined : layout.blocks[selected]);

	const countOf = (device: DeviceId) => ledfx.pixelsOf(device);
	function nameOf(at: number): string {
		const { device } = layout.blocks[at]!;
		const name = ledfx.device(device)?.name ?? m.light_layout_missing();
		const same = layout.blocks.filter((each) => each.device === device);
		const number = same.indexOf(layout.blocks[at]!) + 1;
		return same.length > 1 ? m.light_layout_part({ name, number }) : name;
	}
	const labelOf = (at: number) => {
		const { x, y, across, down } = layout.blocks[at]!;
		return m.light_layout_block({
			name: nameOf(at),
			across,
			down,
			column: x + 1,
			row: y + 1
		});
	};

	// ---- What it is now
	const { places, collisions } = $derived(pictureOf(layout, countOf));
	const lit = $derived(places.filter((place) => place !== undefined).length);
	const gaps = $derived(places.length - lit);
	const segments = $derived(segmentsOf(layout, places));
	const pointer = new LedPointer(() => segments, countOf);
	const hasEmptyEdges = $derived.by(() => {
		const { across, down } = fit(layout);
		return layout.blocks.length > 0 && (across < layout.across || down < layout.down);
	});
	const summary = $derived.by(() => {
		const { across, down } = layout;
		return gaps
			? m.light_layout_summary_gaps({ across, down, lit, gaps })
			: m.light_layout_summary({ across, down, lit });
	});
	const pairs = (found: number[][]) =>
		found
			.map(([a = 0, b = 0]) => m.light_layout_pair({ first: nameOf(a), second: nameOf(b) }))
			.join('; ');
	const shared = $derived(sharedLeds(layout.blocks, countOf));
	const problem = $derived.by(() => {
		if (lit === 0) return m.light_layout_no_led();
		if (collisions.length) return m.light_layout_collisions({ pairs: pairs(collisions) });
		if (shared.length) return m.light_layout_shared({ pairs: pairs(shared) });
		if (segments.length > MOST_SEGMENTS) {
			return m.light_layout_too_many({ most: MOST_SEGMENTS, count: segments.length });
		}
		return submission.problem;
	});

	// ---- What a press on the picture does
	const TOOLS = [
		{ key: 'move', label: m.light_layout_move() },
		{ key: 'none', label: m.light_layout_none() },
		{ key: 'dark', label: m.light_layout_dark() },
		{ key: 'check', label: m.light_layout_check() }
	] as const;
	type Tool = (typeof TOOLS)[number]['key'];
	const HELP: Record<Tool, () => string> = {
		move: m.light_layout_move_about,
		none: m.light_layout_none_about,
		dark: m.light_layout_dark_about,
		check: m.light_layout_check_about
	};
	let tool = $state<Tool>('move');
	let pointed = $state('');
	function choose(next: Tool) {
		tool = next;
		before = undefined;
		pointed = '';
		pointer.show(undefined);
		pointer.on = next === 'check';
	}

	/** The block as it was when the drag began, and whether marks come or go. */
	let before: { block: Block; as: 'none' | 'dark' | undefined } | undefined;
	/** Says what is at a place, and lights it when that is what a press does. */
	function look(at: Spot) {
		const now = layout.blocks[at.block]!;
		const led = ledsOf(now, countOf(now.device)).leds[at.row * now.across + at.column];
		const where = { column: now.x + at.column + 1, row: now.y + at.row + 1 };
		pointed =
			led === undefined
				? m.light_layout_at_nothing(where)
				: m.light_layout_at_led({ ...where, led: led + 1, name: nameOf(at.block) });
		if (tool !== 'check') return;
		pointer.show(
			led === undefined ? undefined : { device_id: now.device, start: led, end: led, invert: false }
		);
	}
	function point(from: Spot, to: Spot, isDone: boolean) {
		if (tool === 'check') return look(to);
		if (tool === 'move') return;
		const now = layout.blocks[to.block]!;
		const isFirst = !before;
		const first = from.row * now.across + from.column;
		before ??= { block: now, as: now.marks[first] === tool ? undefined : tool };
		draft.changeBlock(to.block, mark(before.block, placesBetween(now, from, to), before.as), {
			goesOn: !isFirst
		});
		if (isDone) before = undefined;
	}

	// ---- Devices
	const available = $derived(
		ledfx.devices
			.filter(({ pixels }) => pixels > 0)
			.toSorted(byName)
			.map((device) => {
				const first = firstFree(layout.blocks, device);
				return { device, first, left: device.pixels - first };
			})
	);
	function place(device: Device, first: number, at = { x: 0, y: layout.down }) {
		return { ...guess(ledfx.shapeOf(device), first), ...at };
	}
	function add(device: Device, first: number) {
		draft.change([...layout.blocks, place(device, first)]);
		chosen = layout.blocks.length - 1;
	}
	function replace(at: number, blocks: Block[]) {
		draft.change(layout.blocks.toSpliced(at, 1, ...blocks));
		chosen = undefined;
		void keepFocus();
	}

	async function save() {
		const saved = await submission.run(async () => {
			const config = { rows: layout.down, mapping: 'span' };
			tellSwitchedOff(ledfx, await ledfx.api.updateVirtual(id, { segments, config }));
		});
		if (!saved) return;
		draft.discard();
		toast.success(m.shared_saved());
	}
</script>

{#if light}
	<PageHeader
		back={{ to: href({ name: 'light-settings', id }), label: m.shared_light_settings() }}
		title={m.shared_led_places()}
		{summary}
	>
		<UndoRedo
			canUndo={draft.canUndo}
			canRedo={draft.canRedo}
			undo={() => draft.undo()}
			redo={() => draft.redo()}
			busy={submission.busy}
		/>
		<DropdownMenu.Root>
			<DropdownMenu.Trigger>
				{#snippet child({ props })}
					<Button {...props} variant="outline" size="lg"><PlusIcon />{m.light_layout_add()}</Button>
				{/snippet}
			</DropdownMenu.Trigger>
			<DropdownMenu.Content align="end" class="max-h-80 w-64 overflow-y-auto">
				{#each available as { device, first, left } (device.id)}
					<DropdownMenu.Item disabled={left <= 0} onSelect={() => add(device, first)}>
						<span class="min-w-0 flex-1 truncate">{device.name}</span>
						<span class="text-muted-foreground">
							{left <= 0
								? m.light_layout_all_used()
								: first > 0
									? m.light_layout_left({ count: left })
									: left}
						</span>
					</DropdownMenu.Item>
				{/each}
			</DropdownMenu.Content>
		</DropdownMenu.Root>
	</PageHeader>

	<SaveForm
		label={m.shared_led_places()}
		{submission}
		{problem}
		canSave={draft.isChanged && (!problem || problem === submission.problem)}
		isUnsaved={draft.isChanged}
		isStale={draft.isStale}
		onsave={save}
		ondiscard={() => {
			draft.discard();
			submission.clear();
			chosen = undefined;
		}}
	>
		<div class="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_21rem]">
			<div class="grid grid-cols-1 content-start gap-3">
				<Switcher
					bind:value={() => tool, choose}
					label={m.light_layout_tools()}
					options={TOOLS}
					class="max-sm:grid-flow-row max-sm:grid-cols-2"
				/>
				<p class="text-sm text-muted-foreground">{HELP[tool]()}</p>
				<LayoutPicture
					{layout}
					nameOf={labelOf}
					{countOf}
					bind:selected={() => selected, (at) => (chosen = at)}
					tool={tool === 'move' ? 'move' : 'places'}
					onmove={(at, to, goesOn) =>
						draft.changeBlock(at, { ...layout.blocks[at]!, ...to }, { goesOn })}
					onpoint={point}
					onlook={look}
				/>
				<div
					class="flex flex-wrap items-center justify-between gap-2 text-sm text-muted-foreground"
				>
					<p role="status">
						{pointed || m.light_layout_front()}
					</p>
					{#if hasEmptyEdges}
						<Button variant="ghost" size="sm" onclick={() => draft.fit()}>
							{m.light_layout_cut()}
						</Button>
					{/if}
				</div>
			</div>
			<div class="lg:border-l lg:pl-6">
				{#if block && selected !== undefined}
					{#key `${selected} ${block.device}`}
						<LayoutBlock
							name={nameOf(selected)}
							{block}
							count={countOf(block.device)}
							{pointer}
							onchange={(changed) => draft.changeBlock(selected, changed)}
							onreplace={(blocks) => replace(selected, blocks)}
							onrestart={() => {
								const device = ledfx.device(block.device);
								if (device) replace(selected, [place(device, 0, block)]);
							}}
						/>
					{/key}
				{:else if layout.blocks.length > 0}
					<PageSection title={m.page_devices()}>
						<ul class="grid grid-cols-1 gap-1">
							{#each layout.blocks as { across, down }, at (at)}
								<li>
									<Button
										variant="ghost"
										class="w-full justify-between"
										onclick={() => (chosen = at)}
									>
										<span class="min-w-0 truncate">{nameOf(at)}</span>
										<span class="text-muted-foreground">{across} × {down}</span>
									</Button>
								</li>
							{/each}
						</ul>
					</PageSection>
				{:else}
					<p class="text-sm text-muted-foreground">{m.light_layout_empty()}</p>
				{/if}
			</div>
		</div>
	</SaveForm>
{:else}
	<NotFoundPage />
{/if}

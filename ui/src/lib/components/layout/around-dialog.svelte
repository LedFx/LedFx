<!-- Puts a strip around something, such as a screen or a window. -->
<script lang="ts">
	import { Button } from '$lib/components/ui/button';
	import * as Dialog from '$lib/components/ui/dialog';
	import { Label } from '$lib/components/ui/label';
	import NumberInput from '$lib/components/schema-form/number-input.svelte';
	import Switcher from '$lib/components/switcher.svelte';
	import { around, fit, type Frame, type Side } from '$lib/layout/change';
	import { CORNER_NAMES } from '$lib/layout/corner-names';
	import { CORNERS, type Block, type Corner } from '$lib/layout/layout';
	import { m } from '$lib/paraglide/messages.js';
	import LayoutPicture from './layout-picture.svelte';

	interface Props {
		open: boolean;
		block: Pick<Block, 'device' | 'first'>;
		/** How many LEDs there are from its first one on. */
		count: number;
		ondone: (blocks: Block[]) => void;
	}
	let { open = $bindable(), block, count, ondone }: Props = $props();
	const uid = $props.id();

	const SIDES: { side: Side; label: string }[] = [
		{ side: 'top', label: m.around_dialog_top() },
		{ side: 'right', label: m.around_dialog_right() },
		{ side: 'bottom', label: m.around_dialog_bottom() },
		{ side: 'left', label: m.around_dialog_left() }
	];
	const CORNER_OPTIONS = CORNERS.map((key) => ({ key, label: CORNER_NAMES[key]() }));
	const WAYS = [
		{ key: 'clockwise', label: m.around_dialog_clockwise() },
		{ key: 'back', label: m.around_dialog_other_way() }
	] as const;

	/** As on a screen: 16 to 9. */
	const guess = $derived.by(() => {
		const wide = Math.round((count / 2) * (16 / 25));
		const high = Math.floor(count / 2) - wide;
		return { top: wide, right: high, bottom: count - wide - 2 * high, left: high };
	});
	let typed = $state<Partial<Frame['counts']>>({});
	const counts = $derived({ ...guess, ...typed });
	let corner = $state<Corner>('bottom-left');
	let way = $state<(typeof WAYS)[number]['key']>('clockwise');

	const blocks = $derived(around(block, { counts, corner, clockwise: way === 'clockwise' }));
	const picture = $derived(fit({ blocks }));
	const used = $derived(Object.values(counts).reduce((sum, each) => sum + each, 0));
</script>

<Dialog.Root bind:open onOpenChangeComplete={(isOpen) => !isOpen && (typed = {})}>
	<Dialog.Content class="sm:max-w-lg">
		<Dialog.Header>
			<Dialog.Title>{m.around_dialog_title()}</Dialog.Title>
			<Dialog.Description>
				{m.around_dialog_about()}
			</Dialog.Description>
		</Dialog.Header>
		<LayoutPicture layout={picture} nameOf={() => ''} countOf={() => undefined} />
		<div class="grid grid-cols-2 gap-3">
			{#each SIDES as { side, label } (side)}
				<div class="flex items-center justify-between gap-2">
					<Label for="{uid}-{side}" class="font-normal">{label}</Label>
					<NumberInput
						id="{uid}-{side}"
						class="w-20"
						min={0}
						step={1}
						value={counts[side]}
						onchange={(value) =>
							(typed = { ...typed, [side]: Math.max(0, Math.round(value ?? 0)) })}
					/>
				</div>
			{/each}
		</div>
		<p
			role="status"
			class={['text-sm', used > count ? 'text-destructive' : 'text-muted-foreground']}
		>
			{used > count
				? m.around_dialog_too_many({ used, count })
				: m.around_dialog_used({ used, count })}
		</p>
		<div class="grid gap-2">
			<p class="text-sm font-medium">{m.around_dialog_first_led()}</p>
			<Switcher
				bind:value={corner}
				label={m.around_dialog_first_led()}
				options={CORNER_OPTIONS}
				class="max-sm:grid-flow-row max-sm:grid-cols-2"
			/>
			<Switcher bind:value={way} label={m.around_dialog_way()} options={WAYS} />
		</div>
		<Dialog.Footer>
			<Button variant="outline" size="lg" onclick={() => (open = false)}>
				{m.action_cancel()}
			</Button>
			<Button
				size="lg"
				disabled={used > count || used === 0}
				onclick={() => {
					ondone(picture.blocks);
					open = false;
				}}
			>
				{m.around_dialog_place()}
			</Button>
		</Dialog.Footer>
	</Dialog.Content>
</Dialog.Root>

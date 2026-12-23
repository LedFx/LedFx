<!-- Where a light's pixels are, from its first to its last. -->
<script lang="ts">
	import PlusIcon from '@lucide/svelte/icons/plus';
	import { toast } from 'svelte-sonner';
	import { GAP, type Virtual } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { Label } from '$lib/components/ui/label';
	import { Switch } from '$lib/components/ui/switch';
	import { totalOf } from '$lib/layout/layout';
	import { m } from '$lib/paraglide/messages.js';
	import { LedPointer } from '$lib/state/led-pointer.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { tellSwitchedOff } from '$lib/switched-off';
	import { ListDraft } from '$lib/state/list-draft.svelte';
	import { Submission } from '$lib/state/submission.svelte';
	import LightPart from './light-part.svelte';
	import SaveForm from './save-form.svelte';

	let { light }: { light: Virtual } = $props();
	const ledfx = useLedFx();
	const uid = $props.id();

	const draft = new ListDraft(() => light.segments);
	const parts = $derived(draft.items);
	const submission = new Submission();

	const total = $derived(totalOf(parts));
	const rows = $derived(light.config.rows ?? 1);

	const summary = $derived.by(() => {
		if (rows <= 1 || total <= 0) return m.shared_pixels({ count: total });
		return total % rows === 0
			? m.light_parts_total_rows({ count: total, rows, across: total / rows })
			: m.light_parts_total_uneven({ count: total, rows });
	});

	function discard() {
		draft.discard();
		submission.clear();
	}
	/** A reason is said of a place in the list: moving or removing puts another part there. */
	const forgetReasons = () => submission.forget(...parts.map((_, at) => `segments.${at}`));
	async function save() {
		const segments = parts.map(({ device_id, start, end, invert }) => ({
			device_id,
			start,
			end,
			invert
		}));
		const saved = await submission.run(async () =>
			tellSwitchedOff(ledfx, await ledfx.api.updateVirtual(light.id, { segments }))
		);
		if (saved) {
			discard();
			toast.success(m.shared_saved());
		}
	}

	const pointer = new LedPointer(
		() => parts,
		(device) => ledfx.pixelsOf(device)
	);
	let focused = $state<number>();
	const pointedAt = $derived(parts.find(({ key }) => key === focused));
	$effect(() =>
		pointer.show(pointedAt && ledfx.pixelsOf(pointedAt.device_id) ? { ...pointedAt } : undefined)
	);
</script>

<SaveForm
	label={m.light_parts_label()}
	{submission}
	problem={submission.unplaced((key) => parts.some((_, at) => key === `segments.${at}`))}
	canSave={draft.isChanged && parts.length > 0}
	isUnsaved={draft.isChanged}
	isStale={draft.isStale}
	onsave={save}
	ondiscard={discard}
>
	<div class="flex items-center justify-between gap-4 border-b pb-4">
		<div>
			<Label for="{uid}-point">{m.light_parts_point()}</Label>
			<p id="{uid}-point-help" class="mt-1 text-sm text-muted-foreground">
				{m.light_parts_point_about()}
			</p>
		</div>
		<Switch id="{uid}-point" aria-describedby="{uid}-point-help" bind:checked={pointer.on} />
	</div>

	<ol class="divide-y">
		{#each parts as part, at (part.key)}
			<li
				class="py-4"
				aria-label={m.light_parts_part({ number: at + 1 })}
				onfocusin={() => (focused = part.key)}
				oninput={() => submission.forget(`segments.${at}`)}
			>
				<LightPart
					name={m.light_parts_part({ number: at + 1 })}
					{part}
					error={submission.fields[`segments.${at}`]}
					isFirst={at === 0}
					isLast={at === parts.length - 1}
					onchange={(changes) => {
						submission.forget(`segments.${at}`);
						draft.set(at, changes);
					}}
					onmove={(by) => {
						forgetReasons();
						draft.move(at, by);
					}}
					onremove={() => {
						forgetReasons();
						draft.remove(at);
					}}
				/>
			</li>
		{:else}
			<li class="py-4 text-sm text-muted-foreground">{m.light_parts_none()}</li>
		{/each}
	</ol>

	<div class="flex flex-wrap items-center justify-between gap-2 border-t pt-4">
		<p class="text-sm text-muted-foreground" role="status">
			{summary}
		</p>
		<Button variant="outline" onclick={() => draft.add(ledfx.wholeOf(ledfx.devices[0]?.id ?? GAP))}>
			<PlusIcon />{m.light_parts_add()}
		</Button>
	</div>
</SaveForm>

<!-- Makes a light of the pixels of one or more devices. -->
<script lang="ts">
	import type { DeviceId } from '$lib/api/types';
	import { arrange } from '$lib/layout/change';
	import { toSegments } from '$lib/layout/layout';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo, router } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { byName } from '$lib/text';
	import Checklist from './checklist.svelte';
	import Choice from './choice.svelte';
	import NameDialog from './name-dialog.svelte';
	import PlayPicture from './play-picture.svelte';

	let { open = $bindable() }: { open: boolean } = $props();
	const ledfx = useLedFx();

	const WAYS = [
		{ value: 'line', label: m.new_light_line() },
		{ value: 'picture', label: m.new_light_picture() },
		{ value: 'each', label: m.new_light_each() }
	] as const;
	type Way = (typeof WAYS)[number]['value'];
	const MEANING: Record<Way, () => string> = {
		line: m.new_light_line_about,
		picture: m.new_light_picture_about,
		each: m.new_light_each_about
	};

	let picked = $state<Record<DeviceId, boolean>>({});
	let chosenWay = $state<Way>();
	const devices = $derived(ledfx.devices.filter(({ pixels }) => pixels > 0).toSorted(byName));
	const chosen = $derived(devices.filter(({ id }) => picked[id]));
	const shapes = $derived(chosen.map((device) => ledfx.shapeOf(device)));
	const way = $derived(
		chosenWay ??
			(shapes.length > 0 && shapes.every(({ rows = 1 }) => rows > 1) ? 'picture' : 'line')
	);

	async function save(name: string) {
		const asPicture = way === 'picture';
		const layout = arrange(shapes);
		const segments = asPicture
			? toSegments(layout, (device) => ledfx.pixelsOf(device))
			: chosen.map(({ id }) => ledfx.wholeOf(id));
		const from = router.current;
		const id = await ledfx.api.addVirtual(name, segments, {
			rows: asPicture ? layout.down : 1,
			mapping: way === 'each' ? 'copy' : 'span'
		});
		goTo({ name: asPicture ? 'light-layout' : 'light', id }, { from });
	}
</script>

<NameDialog
	bind:open
	title={m.shared_new_light()}
	description={m.new_light_about()}
	taken={ledfx.namesOfLights}
	missing={chosen.length > 0 ? undefined : m.new_light_none()}
	{save}
	onclosed={() => {
		picked = {};
		chosenWay = undefined;
	}}
>
	<Checklist
		legend={m.page_devices()}
		items={devices}
		isIn={({ id }) => picked[id] ?? false}
		onpick={({ id }, value) => (picked[id] = value)}
		noteOn={({ pixels }) => m.shared_pixels({ count: pixels })}
	/>
	<div class="grid gap-2">
		<Choice
			legend={m.new_light_how()}
			options={[...WAYS]}
			isChosen={(value) => value === way}
			onchoose={(value) => (chosenWay = value)}
			class="grid-cols-3"
		>
			{#snippet picture(value)}<PlayPicture as={value} />{/snippet}
		</Choice>
		<p class="min-h-10 text-sm text-muted-foreground" role="status">{MEANING[way]()}</p>
	</div>
</NameDialog>

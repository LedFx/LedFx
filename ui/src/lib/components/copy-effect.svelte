<!-- Starts what a light does on others too, with the same settings. -->
<script lang="ts">
	import { toast } from 'svelte-sonner';
	import type { Effect, Virtual, VirtualId } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { tellSwitchedOff } from '$lib/switched-off';
	import { inWords, whyNot } from '$lib/text';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import Checklist from './checklist.svelte';
	import ConfirmDialog from './confirm-dialog.svelte';

	interface Props {
		open: boolean;
		light: Virtual;
		effect: Effect;
	}
	let { open = $bindable(), light, effect }: Props = $props();
	const ledfx = useLedFx();

	const others = $derived(ledfx.virtuals.filter(({ id }) => id !== light.id));
	let picked = $state<Record<VirtualId, boolean>>({});
	const names = (lights: Virtual[]) => inWords(lights.map(({ name }) => m.shared_quoted({ name })));
	const targets = $derived(others.filter(({ id }) => picked[id]));

	async function copy() {
		const chosen = targets;
		const { missed, switchedOff } = await ledfx.api.copyEffect(
			light.id,
			chosen.map(({ id }) => id)
		);
		tellSwitchedOff(ledfx, switchedOff);
		if (missed.length === 0)
			return void toast.success(m.copy_effect_done({ names: names(chosen) }));
		const refused = chosen.filter(({ id }) => missed.some((each) => each.virtual_id === id));
		toast.warning(m.copy_effect_missed({ names: names(refused) }), {
			description: whyNot(missed, ledfx.nameOf)
		});
	}
</script>

<ConfirmDialog
	bind:open
	title={m.copy_effect_title({ effect: ledfx.effectName(effect.type) })}
	description={m.copy_effect_about()}
	action={m.action_copy()}
	variant="default"
	canConfirm={targets.length > 0}
	confirm={copy}
	onclosed={() => (picked = {})}
>
	<Checklist
		legend={m.page_lights()}
		items={others}
		isIn={({ id }) => picked[id] ?? false}
		onpick={({ id }, value) => (picked[id] = value)}
		noteOn={ledfx.doing}
	/>
</ConfirmDialog>

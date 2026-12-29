<!-- Saves what the lights do now as a scene, new or existing. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import { toast } from 'svelte-sonner';
	import type { Scene, Virtual, VirtualId } from '$lib/api/types';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { comesOn } from '$lib/switched-off';
	import Checklist from './checklist.svelte';
	import NameDialog from './name-dialog.svelte';

	/** scene: the one to put the lights in. Without it, a new one. */
	let {
		open = $bindable(),
		scene,
		onclosed
	}: { open: boolean; scene?: Scene; onclosed?: () => void } = $props();
	const ledfx = useLedFx();

	/** Only what was changed by hand: until then a new scene has every light. */
	let picked = $state<Record<VirtualId, boolean>>({});
	const isIn = (light: Virtual) =>
		picked[light.id] ??
		(scene ? scene.virtuals.some((entry) => entry.virtual_id === light.id) : true);
	const chosen = $derived(ledfx.virtuals.filter(isIn));
	const lights = $derived(chosen.map(({ id }) => id));

	async function save(name: string) {
		if (scene) await ledfx.api.retakeScene(scene.id, name, lights);
		else await ledfx.api.addScene(name, lights);
		toast.success(m.save_scene_saved({ name }));
	}
</script>

<NameDialog
	bind:open
	title={scene ? m.action_update_name({ name: scene.name }) : m.shared_save_scene()}
	description={scene ? m.save_scene_update_about() : m.save_scene_about()}
	action={scene && m.action_update()}
	initial={scene?.name}
	taken={ledfx.scenes.filter(({ id }) => id !== scene?.id).map(({ name }) => name)}
	missing={lights.length > 0 ? undefined : m.save_scene_none()}
	{save}
	onclosed={() => {
		picked = {};
		onclosed?.();
	}}
>
	<Checklist
		legend={m.shared_lights()}
		items={ledfx.virtuals}
		{isIn}
		onpick={(light, value) => (picked[light.id] = value)}
		noteOn={(light) => (comesOn(light, chosen) ? m.save_scene_off_now() : ledfx.doing(light))}
	/>
</NameDialog>

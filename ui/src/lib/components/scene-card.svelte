<!-- A scene: what its lights will look like. Press it to start. -->
<script lang="ts">
	import { toast } from 'svelte-sonner';
	import type { Scene, VirtualId } from '$lib/api/types';
	import * as DropdownMenu from '$lib/components/ui/dropdown-menu';
	import { m } from '$lib/paraglide/messages.js';
	import { sceneRemovalSentences } from '$lib/removal';
	import { tellSwitchedOff } from '$lib/switched-off';
	import { listed, whyNot } from '$lib/text';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import NameDialog from './name-dialog.svelte';
	import RemovalList from './removal-list.svelte';
	import ConfirmDialog from './confirm-dialog.svelte';
	import SaveScene from './save-scene.svelte';
	import ScenePicture from './scene-picture.svelte';
	import StartCard from './start-card.svelte';

	let { scene }: { scene: Scene } = $props();
	const ledfx = useLedFx();
	// Not the scene itself: each reading of the store would ask again.
	const id = $derived(scene.id);

	let changing = $state(false);
	let renaming = $state(false);
	let removing = $state(false);
	const nameOf = (id: VirtualId) => ledfx.virtual(id)?.name ?? m.shared_removed_light();
	const summary = $derived(
		scene.virtuals.length === 0
			? m.shared_no_lights()
			: listed(scene.virtuals.map(({ virtual_id: id }) => nameOf(id)))
	);

	const others = $derived(
		ledfx.scenes.filter((each) => each.id !== scene.id).map(({ name }) => name)
	);

	async function start() {
		const { missed, switchedOff } = await ledfx.api.startScene(scene.id);
		tellSwitchedOff(ledfx, switchedOff);
		if (missed.length > 0) {
			toast.warning(m.scene_card_missed({ name: scene.name }), {
				description: whyNot(missed, nameOf)
			});
		}
	}
</script>

<StartCard name={scene.name} {summary} current={scene.active} {start}>
	<ScenePicture {scene} />
	{#snippet menu()}
		<DropdownMenu.Item onSelect={() => (changing = true)}>
			{m.scene_card_change_more()}
		</DropdownMenu.Item>
		<DropdownMenu.Item onSelect={() => (renaming = true)}>
			{m.action_rename_more()}
		</DropdownMenu.Item>
		<DropdownMenu.Item variant="destructive" onSelect={() => (removing = true)}>
			{m.action_remove_more()}
		</DropdownMenu.Item>
	{/snippet}
</StartCard>

<SaveScene bind:open={changing} {scene} />
<NameDialog
	bind:open={renaming}
	title={m.scene_card_rename()}
	initial={scene.name}
	taken={others}
	save={(name) => ledfx.api.renameScene(scene.id, name)}
/>
<ConfirmDialog
	bind:open={removing}
	title={m.remove_title({ name: scene.name })}
	description={m.scene_card_remove_about()}
	confirm={() => ledfx.api.removeScene(scene.id)}
>
	<RemovalList
		sentences={ledfx.api
			.sceneRemoval(id)
			.then((removal) => sceneRemovalSentences(removal, ledfx.nameOf))}
	/>
</ConfirmDialog>

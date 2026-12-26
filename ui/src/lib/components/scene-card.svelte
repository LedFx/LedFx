<!-- A scene: what its lights will look like. Press it to start. -->
<script lang="ts">
	import { toast } from 'svelte-sonner';
	import type { Scene, VirtualId } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { sceneRemovalSentences } from '$lib/removal';
	import { listed } from '$lib/text';
	import { Draft } from '$lib/state/draft.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { PictureList } from '$lib/state/picture-list.svelte';
	import { startScene } from '$lib/state/start-scene';
	import NameDialog from './name-dialog.svelte';
	import RemovalList from './removal-list.svelte';
	import RemoveDialog from './remove-dialog.svelte';
	import SaveScene from './save-scene.svelte';
	import ScenePicture from './scene-picture.svelte';
	import PictureDialog from './schema-form/picture-dialog.svelte';
	import StartCard from './start-card.svelte';

	let { scene }: { scene: Scene } = $props();
	const ledfx = useLedFx();
	// Not the scene itself: each reading of the store would ask again.
	const id = $derived(scene.id);

	let changing = $state(false);
	let renaming = $state(false);
	let removing = $state(false);

	let picturing = $state(false);
	const pictures = new PictureList(ledfx);
	const draft = new Draft(
		({ picture }) => ledfx.api.setScenePicture(id, picture as string),
		(_key, _value, reason) =>
			toast.error(m.scene_card_picture_failed({ name: scene.name }), { description: reason })
	);
	const picture = $derived(draft.over({ picture: scene.picture }).picture as string);

	const nameOf = (id: VirtualId) => ledfx.virtual(id)?.name ?? m.shared_removed_light();
	const summary = $derived(
		scene.virtuals.length === 0
			? m.shared_no_lights()
			: listed(scene.virtuals.map(({ virtual_id: id }) => nameOf(id)))
	);

	const others = $derived(
		ledfx.scenes.filter((each) => each.id !== scene.id).map(({ name }) => name)
	);
</script>

<StartCard
	name={scene.name}
	{summary}
	current={scene.active}
	start={() => startScene(ledfx, scene)}
	menu={{
		change: () => (changing = true),
		changeLabel: m.scene_card_change_more(),
		rename: () => (renaming = true),
		picture: () => (picturing = true),
		remove: () => (removing = true)
	}}
>
	<ScenePicture
		scene={{ ...scene, picture }}
		version={pictures.all?.find(({ path }) => path === picture)?.version}
	/>
</StartCard>

<SaveScene bind:open={changing} {scene} />
<NameDialog
	bind:open={renaming}
	title={m.action_rename_name({ name: scene.name })}
	initial={scene.name}
	taken={others}
	save={(name) => ledfx.api.renameScene(scene.id, name)}
/>
<PictureDialog
	bind:open={picturing}
	path={picture}
	list={pictures}
	none={m.scene_card_picture_none()}
	about={m.scene_card_picture_about()}
	onchange={(path) => draft.set('picture', path)}
/>
<RemoveDialog
	bind:open={removing}
	name={scene.name}
	description={m.scene_card_remove_about()}
	remove={() => ledfx.api.removeScene(scene.id)}
>
	<RemovalList
		sentences={ledfx.api
			.sceneRemoval(id)
			.then((removal) => sceneRemovalSentences(removal, ledfx.nameOf))}
	/>
</RemoveDialog>

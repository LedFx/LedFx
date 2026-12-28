<!-- Offers a soft warm light for when the sound stops, until a scene is chosen for that. -->
<script lang="ts">
	import { toast } from 'svelte-sonner';
	import type { SceneId } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { freeName } from '$lib/text';
	import { WARM_LIGHT, warmLights } from '$lib/warm-light';

	const ledfx = useLedFx();
	const silence = $derived(
		ledfx.config.silence_scene as { action?: { type: string; scene_id?: string } } | undefined
	);
	// Also while it is switched off: one press doesn't replace what somebody chose.
	const hasScene = $derived(silence?.action?.type === 'scene' && !!silence.action.scene_id);
	const lights = $derived(warmLights(ledfx.virtuals));

	let busy = $state(false);
	/** Made by a press that couldn't set it for silence: the next press takes it. */
	let made: { scene_id: SceneId; name: string } | undefined;
	async function make() {
		busy = true;
		await attempt(m.warm_silence_failed(), async () => {
			// Asked, as the page's own list may have missed the one that was made.
			const scenes = await ledfx.api.scenes();
			if (!scenes.some(({ id }) => id === made?.scene_id)) made = undefined;
			if (!made) {
				const names = scenes.map(({ name }) => name);
				const name = freeName(m.warm_silence_name(), names);
				made = { scene_id: await ledfx.api.addSceneOf(name, lights, WARM_LIGHT), name };
			}
			const { scene_id, name } = made;
			if (hasScene) {
				// Somebody chose one meanwhile, and it stays.
				made = undefined;
				await ledfx.api.removeScene(scene_id);
				toast.info(m.warm_silence_chosen());
				return;
			}
			const action = { type: 'scene', scene_id };
			await ledfx.api.updateConfig({ silence_scene: { enabled: true, action } });
			made = undefined;
			toast.success(m.warm_silence_done(), { description: m.warm_silence_done_about({ name }) });
		});
		busy = false;
	}
</script>

{#if ledfx.loaded && !hasScene && lights.length > 0}
	<div class="mt-4 flex flex-wrap items-center gap-x-6 gap-y-2 border-t pt-4">
		<p class="min-w-48 flex-1 text-sm text-muted-foreground">{m.warm_silence_about()}</p>
		<Button variant="outline" disabled={busy} onclick={make}>{m.warm_silence_make()}</Button>
	</div>
{/if}

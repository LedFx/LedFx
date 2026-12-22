<!-- Offers a soft warm light for when the sound stops, until a scene is chosen for that. -->
<script lang="ts">
	import { toast } from 'svelte-sonner';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { freeName } from '$lib/text';
	import { WARM_LIGHT, warmLights } from '$lib/warm-light';

	const ledfx = useLedFx();
	const now = $derived(
		ledfx.config.silence_scene as { enabled?: boolean; action?: { type: string } } | undefined
	);
	const hasScene = $derived(!!now?.enabled && now.action?.type === 'scene');
	const lights = $derived(warmLights(ledfx.virtuals));

	let busy = $state(false);
	async function make() {
		busy = true;
		const name = freeName(
			m.warm_silence_name(),
			ledfx.scenes.map(({ name }) => name)
		);
		await attempt(m.warm_silence_failed(), async () => {
			const scene_id = await ledfx.api.addSceneOf(name, lights, WARM_LIGHT);
			const action = { type: 'scene', scene_id };
			await ledfx.api.updateConfig({ silence_scene: { enabled: true, action } });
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

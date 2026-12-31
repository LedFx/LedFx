<script lang="ts">
	import PaletteIcon from '@lucide/svelte/icons/palette';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import type { Virtual } from '$lib/api/types';
	import AllLights from '$lib/components/all-lights.svelte';
	import ByItself from '$lib/components/by-itself.svelte';
	import EmptyState from '$lib/components/empty-state.svelte';
	import FirstQuestions from '$lib/components/first-questions.svelte';
	import FirstSteps from '$lib/components/first-steps.svelte';
	import LightCard from '$lib/components/light-card.svelte';
	import NewLight from '$lib/components/new-light.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import Player from '$lib/components/player.svelte';
	import SaveScene from '$lib/components/save-scene.svelte';
	import TryOnScreen from '$lib/components/try-on-screen.svelte';
	import UpdateAvailable from '$lib/components/update-available.svelte';
	import { Button } from '$lib/components/ui/button';
	import { keepFocus } from '$lib/focus';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo, href } from '$lib/router.svelte';
	import { keptOrder } from '$lib/text';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { preferences } from '$lib/state/preferences.svelte';

	const ledfx = useLedFx();
	let saving = $state(false);
	let making = $state(false);
	const inOrder = keptOrder<Virtual>();
	const lights = $derived(inOrder(ledfx.virtuals));
	const on = $derived(lights.filter((light) => light.active).length);
	/** Why the lights don't show what the previews do. */
	const whyStill = $derived.by(() => {
		if (ledfx.paused) return m.lights_not_sending();
		const silence = ledfx.system?.silence_scene;
		if (silence?.lights_let_go) return m.lights_let_go();
		// LedFx has taken the effects off the lights meanwhile.
		if (silence?.state === 'silence_active') return m.lights_silence();
	});
</script>

<PageHeader
	title={m.page_lights()}
	summary={lights.length > 0 ? m.lights_on({ on, total: lights.length }) : undefined}
>
	<Button variant="ghost" size="lg" class="text-muted-foreground" href={href({ name: 'colors' })}>
		<PaletteIcon />{m.page_colors()}
	</Button>
	{#if lights.length > 0}
		<Button variant="outline" size="lg" disabled={on === 0} onclick={() => (saving = true)}>
			{m.shared_save_scene()}
		</Button>
	{/if}
	{#if ledfx.devices.length > 0}
		<Button size="lg" onclick={() => (making = true)}><PlusIcon />{m.shared_new_light()}</Button>
	{/if}
</PageHeader>

<!-- Only here, where LedFx opens. On the way to something else it would be in the way. -->
<FirstQuestions />
<FirstSteps save={() => (saving = true)} make={() => (making = true)} />
<UpdateAvailable />

{#if ledfx.virtuals.length > 0}
	<Player />
	<!-- No message says that the music has stopped: it can do that often. -->
	<div role="status">
		<ByItself
			when={!!whyStill}
			says={ledfx.paused ? m.lights_paused() : undefined}
			stays
			action={{ label: m.page_settings(), onClick: () => goTo({ name: 'settings' }) }}
		>
			<p class="mb-4 text-sm text-muted-foreground">
				{whyStill}
				{#if ledfx.paused}
					<a href={href({ name: 'settings' })} class="text-link">{m.page_settings()}</a>
				{/if}
			</p>
		</ByItself>
	</div>
	<AllLights />
	<ul class="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
		{#each lights as light (light.id)}
			<li><LightCard {light} /></li>
		{/each}
	</ul>
{:else if preferences.firstStepsClosed}
	<EmptyState title={m.lights_none()}>
		{m.lights_none_about()}
		<a href={href({ name: 'add-device' })} class="text-link">{m.page_add_device()}</a>
		{#if ledfx.devices.length === 0}<div class="mt-4"><TryOnScreen /></div>{/if}
	</EmptyState>
{/if}

<!-- The first steps may be gone with the button that opened it. -->
<SaveScene bind:open={saving} onclosed={keepFocus} />
<NewLight bind:open={making} />

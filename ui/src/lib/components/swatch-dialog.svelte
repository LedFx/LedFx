<!-- Changes the look of a saved color or gradient, and shows the lights that have it. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import type { Swatch, SwatchKind, Virtual } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import * as Dialog from '$lib/components/ui/dialog';
	import { Draft } from '$lib/state/draft.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import ErrorText from './error-text.svelte';
	import LightPreview from './light-preview.svelte';
	import LookEditor from './schema-form/look-editor.svelte';
	import UseList from './use-list.svelte';

	interface Props {
		open: boolean;
		kind: SwatchKind;
		swatch: Swatch;
		/** The lights that have it. */
		lights: Virtual[];
	}
	let { open = $bindable(), kind, swatch, lights }: Props = $props();
	const ledfx = useLedFx();

	let refusals = $state(0);
	const draft = new Draft(
		({ css }) => ledfx.api.updateSwatch(kind, swatch.id, { css: css as string }),
		() => refusals++
	);
	const css = $derived(draft.over({ css: swatch.css }).css as string);
</script>

<Dialog.Root bind:open onOpenChangeComplete={(isOpen) => !isOpen && draft.clearErrors()}>
	<Dialog.Content class="max-h-[85dvh] overflow-y-auto sm:max-w-md">
		<Dialog.Header>
			<Dialog.Title>{swatch.name}</Dialog.Title>
			<Dialog.Description>
				{m.swatch_dialog_about()}
			</Dialog.Description>
		</Dialog.Header>
		<!-- A refused look starts the editor again, from what LedFx has. The next change doesn't. -->
		{#key refusals}
			<LookEditor {kind} {css} onchange={(css) => draft.set('css', css)} />
		{/key}
		<ErrorText message={draft.errors.css} over={draft.past.css} />
		{#if lights.length > 0}
			<ul class="grid gap-3" aria-label={m.swatch_dialog_lights()}>
				{#each lights as light (light.id)}
					<li class="overflow-hidden rounded-lg border">
						<LightPreview {light} />
						<p class="border-t px-3 py-1.5 font-medium">{light.name}</p>
					</li>
				{/each}
			</ul>
		{:else}
			<p class="text-muted-foreground">{m.swatch_dialog_no_light()}</p>
		{/if}
		<!-- Not needed to go on: without an answer the sentence above still says it. -->
		{#await ledfx.api.swatchUse(kind, swatch.id) then { scenes, presets, effects }}
			<UseList use={{ scenes, presets, effects }} />
		{:catch}{/await}
		<Dialog.Footer>
			<Button variant="outline" size="lg" onclick={() => (open = false)}>
				{m.swatch_dialog_done()}
			</Button>
		</Dialog.Footer>
	</Dialog.Content>
</Dialog.Root>

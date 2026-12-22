<script lang="ts">
	import type { Settings, VirtualId } from '$lib/api/types';
	import DuplicateLight from '$lib/components/duplicate-light.svelte';
	import LayoutPicture from '$lib/components/layout/layout-picture.svelte';
	import LightParts from '$lib/components/light-parts.svelte';
	import LightPreview from '$lib/components/light-preview.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import RemovalList from '$lib/components/removal-list.svelte';
	import RemoveButton from '$lib/components/remove-button.svelte';
	import SettingsForm from '$lib/components/settings-form.svelte';
	import SplitLight from '$lib/components/split-light.svelte';
	import { Button } from '$lib/components/ui/button';
	import { fromSegments } from '$lib/layout/layout';
	import { m } from '$lib/paraglide/messages.js';
	import { removalSentences } from '$lib/removal';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import NotFoundPage from './not-found-page.svelte';

	let { id }: { id: VirtualId } = $props();
	const ledfx = useLedFx();
	const light = $derived(ledfx.virtual(id));

	const rows = $derived(Number(light?.config.rows ?? 1));
	const layout = $derived(rows > 1 && light ? fromSegments(light.segments, rows) : undefined);
	/** Where the LEDs are says the rows. */
	const HIDDEN = ['rows'];
	const fields = $derived(
		ledfx.fieldsOf(ledfx.settings.light).filter(({ key }) => !HIDDEN.includes(key))
	);
	const isCopied = $derived(light?.config.mapping === 'copy');

	const save = async (config: Settings) => void (await ledfx.api.updateVirtual(id, { config }));
</script>

{#if light}
	<PageHeader
		back={{ to: href({ name: 'light', id }), label: light.name }}
		title={m.shared_light_settings()}
	>
		<DuplicateLight {light} />
		<SplitLight {light} />
		<!-- A device's own light, and those for its parts, go when the device goes. -->
		{#if !light.device_id && !light.auto_generated}
			<RemoveButton
				name={light.name}
				description={m.light_settings_remove_about()}
				remove={() => ledfx.api.removeVirtual(id)}
				next={{ name: 'lights' }}
			>
				<RemovalList
					sentences={ledfx.api
						.lightRemoval(id)
						.then((removal) => removalSentences(removal, ledfx.nameOf))}
				/>
			</RemoveButton>
		{/if}
	</PageHeader>

	<div class="mb-6"><LightPreview {light} large /></div>
	<div class="grid grid-cols-1 items-start gap-6 lg:grid-cols-2">
		<section aria-labelledby="look">
			<h2 id="look" class="mb-3 font-medium">{m.light_settings_look()}</h2>
			<SettingsForm label={m.shared_light_settings()} {fields} config={light.config} {save} />
		</section>
		<section aria-labelledby="pixels">
			<h2 id="pixels" class="mb-3 font-medium">{m.shared_led_places()}</h2>
			{#if layout && !isCopied}
				<div class="panel">
					<LayoutPicture
						{layout}
						nameOf={() => ''}
						countOf={(device) => ledfx.pixelsOf(device)}
						class="rounded-b-none"
					/>
					<div class="flex flex-wrap items-center justify-between gap-2 p-4 md:px-5">
						<p class="text-sm text-muted-foreground">
							{m.light_settings_size({ across: layout.across, down: layout.down })}
						</p>
						<Button href={href({ name: 'light-layout', id })}>{m.action_change()}</Button>
					</div>
				</div>
			{:else}
				<LightParts {light} />
				{#if !isCopied}
					<p class="mt-3 text-sm text-muted-foreground">
						{m.light_settings_matrix()}
						<a href={href({ name: 'light-layout', id })} class="text-link">
							{m.light_settings_place()}
						</a>
					</p>
				{/if}
			{/if}
		</section>
	</div>
{:else}
	<NotFoundPage />
{/if}

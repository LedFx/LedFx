<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import type { Settings, Venue, VenueId, VirtualId } from '$lib/api/types';
	import Checklist from '$lib/components/checklist.svelte';
	import ConfirmDialog from '$lib/components/confirm-dialog.svelte';
	import LightCard from '$lib/components/light-card.svelte';
	import DeskSwitch from '$lib/components/desk-switch.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import RemoveButton from '$lib/components/remove-button.svelte';
	import SettingsForm from '$lib/components/settings-form.svelte';
	import { Button } from '$lib/components/ui/button';
	import VenuePads from '$lib/components/venue-pads.svelte';
	import { resized } from '$lib/pads';
	import { href } from '$lib/router.svelte';
	import { parseFields } from '$lib/schema/fields';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import NotFoundPage from './not-found-page.svelte';

	const size = { type: 'integer', minimum: 1, maximum: 16 };
	const FIELDS = parseFields({
		required: ['name'],
		properties: {
			name: { type: 'string', title: m.shared_name() },
			rows: { ...size, title: m.venue_page_rows() },
			columns: { ...size, title: m.venue_page_columns() }
		}
	});

	let { id }: { id: VenueId } = $props();
	const ledfx = useLedFx();
	const venue = $derived(ledfx.venue(id));
	const lights = $derived(venue?.lights.flatMap((light) => ledfx.virtual(light) ?? []) ?? []);

	async function save(changes: Settings) {
		const { name, ...size } = changes as Partial<Venue>;
		const { rows, columns } = { ...venue!, ...size };
		const isResized = 'rows' in size || 'columns' in size;
		await ledfx.api.updateVenue(id, { name, ...(isResized && resized(venue!, { rows, columns })) });
	}

	let choosing = $state(false);
	let picked = $state<Record<VirtualId, boolean>>({});
	const isIn = ({ id: light }: { id: VirtualId }) =>
		picked[light] ?? venue?.lights.includes(light) ?? false;
	async function choose() {
		await ledfx.api.setVenueLights(
			id,
			ledfx.virtuals.filter(isIn).map((light) => light.id)
		);
	}
</script>

{#if venue}
	<PageHeader
		back={{ to: href({ name: 'venues' }), label: m.page_venues() }}
		title={venue.name}
		summary={m.venue_page_summary()}
	>
		{#if venue.desk}
			<DeskSwitch
				of={venue.name}
				isPaused={venue.desk.isPaused}
				pause={(paused) => ledfx.api.setVenueDeskPaused(id, paused)}
			/>
		{/if}
		<RemoveButton
			name={venue.name}
			description={m.shared_venue_remove_about()}
			remove={() => ledfx.api.removeVenue(id)}
			next={{ name: 'venues' }}
		/>
	</PageHeader>

	<div class="grid items-start gap-6 lg:grid-cols-[3fr_2fr]">
		<section aria-labelledby="pads">
			<h2 id="pads" class="mb-3 font-medium">{m.shared_pads()}</h2>
			<VenuePads {venue} />
		</section>
		<section aria-labelledby="lights" class="lg:row-span-2">
			<div class="mb-3 flex items-center justify-between gap-3">
				<h2 id="lights" class="font-medium">{m.shared_lights()}</h2>
				<Button variant="outline" onclick={() => (choosing = true)}>{m.venue_page_choose()}</Button>
			</div>
			<div class="grid gap-4 sm:grid-cols-2 lg:grid-cols-1">
				{#each lights as light (light.id)}
					<LightCard {light} />
				{:else}
					<p class="text-sm text-muted-foreground">{m.venue_page_no_lights()}</p>
				{/each}
			</div>
		</section>
		<section aria-labelledby="settings">
			<h2 id="settings" class="mb-3 font-medium">{m.venue_page_size()}</h2>
			<SettingsForm label={m.venue_page_form()} fields={FIELDS} config={{ ...venue }} {save} />
		</section>
	</div>

	<ConfirmDialog
		bind:open={choosing}
		title={m.venue_page_dialog({ name: venue.name })}
		description={m.venue_page_dialog_about()}
		action={m.action_save()}
		variant="default"
		confirm={choose}
		onclosed={() => (picked = {})}
	>
		<Checklist
			legend={m.shared_lights()}
			items={ledfx.virtuals}
			{isIn}
			onpick={(light, value) => (picked[light.id] = value)}
			noteOn={(light) => ledfx.venueOf(light.id)?.name ?? ''}
		/>
	</ConfirmDialog>
{:else}
	<NotFoundPage />
{/if}

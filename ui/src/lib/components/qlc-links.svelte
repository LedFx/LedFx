<!-- What QLC+ does when something happens in LedFx. -->
<script lang="ts">
	import { Reading } from '$lib/state/reading.svelte';
	import type { Integration, QlcEvent, QlcLink, QlcWidget } from '$lib/api/types';
	import { happenings, isSame, labelOf } from '$lib/happenings';
	import { m } from '$lib/paraglide/messages.js';
	import { isLettingGo, type QlcValue } from '$lib/qlc';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { listed } from '$lib/text';
	import ErrorText from './error-text.svelte';
	import LinkList from './link-list.svelte';
	import QlcLinkDialog from './qlc-link-dialog.svelte';

	let { of: integration }: { of: Integration } = $props();
	const ledfx = useLedFx();

	let widgets = $state.raw<QlcWidget[]>([]);
	let links = $state.raw<QlcLink[]>();
	let events = $state.raw<QlcEvent[]>([]);
	const reading = new Reading(async () => {
		[events, links] = await Promise.all([
			ledfx.api.qlcEvents(integration.id),
			ledfx.api.qlcLinks(integration.id)
		]);
		widgets = await ledfx.api.qlcWidgets(integration.id);
	});
	const isConnected = $derived(integration.state === 'connected');
	$effect(() => {
		// Its widgets come with the connection, and LedFx offers the scenes and effects it has now.
		void [isConnected, ledfx.scenes, ledfx.effectTypes];
		void reading.read();
	});

	let editing = $state(false);
	/** Without one, the dialog makes a new one. */
	let edited = $state.raw<QlcLink>();
	function edit(link?: QlcLink) {
		edited = link;
		editing = true;
	}

	const all = $derived(happenings(events));
	function summaryOf({ values }: QlcLink): string {
		const known = widgets.filter(({ id }) => id in values);
		const count = Object.keys(values).length;
		if (known.length < count) return m.qlc_links_widgets({ count });
		return listed(known.map(({ id, name, kind }) => worded(name, kind, values[id]!)));
	}

	/** A widget with what it gets. */
	function worded(name: string, kind: QlcWidget['kind'], value: QlcValue): string {
		if (kind === 'slider') return m.qlc_links_value({ name, value });
		const isOff = isLettingGo(value);
		if (kind === 'button')
			return isOff ? m.qlc_links_let_go({ name }) : m.qlc_links_pressed({ name });
		return isOff ? m.qlc_links_off({ name }) : m.qlc_links_on({ name });
	}
</script>

<!-- As high as with the reason why none can be added. -->
{#snippet room()}
	<p class="invisible py-1.5 text-sm">{m.qlc_links_blocked()}</p>
{/snippet}

<div class="panel">
	<ErrorText message={reading.problem} class="p-4" />
	<LinkList
		{links}
		failed={reading.problem !== undefined}
		about={(link) => ({
			label: labelOf(all, link.when),
			summary: summaryOf(link),
			isOn: link.active
		})}
		empty={m.qlc_links_empty()}
		blocked={isConnected ? undefined : m.qlc_links_blocked()}
		beside={room}
		turn={(link, on) => reading.change(ledfx.api.setQlcLinkActive(integration.id, link.id, on))}
		{edit}
		remove={(link) => reading.change(ledfx.api.removeQlcLink(integration.id, link.id))}
		removeAbout={m.qlc_links_remove_about()}
	/>
</div>
<QlcLinkDialog
	bind:open={editing}
	link={edited}
	choices={all.filter(
		({ when }) =>
			(edited && isSame(edited.when, when)) || !links?.some((link) => isSame(link.when, when))
	)}
	{widgets}
	save={(draft) =>
		reading.change(ledfx.api.saveQlcLink(integration.id, { ...draft, id: edited?.id }))}
/>

<!-- What a lighting desk does with the lights, and whether anything comes from it. -->
<script lang="ts">
	import { onMount } from 'svelte';
	import { messageOf } from '$lib/api/errors';
	import type { DmxEntry, DmxLink, Integration } from '$lib/api/types';
	import type { DmxValues } from '$lib/dmx';
	import { m } from '$lib/paraglide/messages.js';
	import { latest } from '$lib/state/latest';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { listed } from '$lib/text';
	import DmxLinkDialog from './dmx-link-dialog.svelte';
	import ErrorText from './error-text.svelte';
	import LinkList from './link-list.svelte';
	import QuickSwitch from './quick-switch.svelte';
	import StatusText from './status-text.svelte';

	let { of: integration }: { of: Integration } = $props();
	const ledfx = useLedFx();

	let links = $state.raw<DmxEntry[]>([]);
	let values = $state.raw<DmxValues>({});
	let problem = $state<string>();
	const read = latest(async () => {
		try {
			links = await ledfx.api.dmxLinks(integration.id);
			problem = undefined;
		} catch (error) {
			problem = messageOf(error);
		}
	});
	// A change of the links is told as a change of the integration, which is then another object.
	$effect(() => {
		void integration;
		void read();
	});
	/** LedFx doesn't tell when a desk comes or goes. */
	const LOOK_EVERY = 2000;
	onMount(() => {
		const look = async () => {
			values = await ledfx.api.dmxValues(integration.id).catch(() => values);
		};
		void look();
		const timer = setInterval(() => document.hidden || void look(), LOOK_EVERY);
		return () => clearInterval(timer);
	});

	const universes = $derived(Object.keys(values));
	const heard = $derived(
		m.dmx_links_heard({ count: universes.length, universes: listed(universes) })
	);

	let editing = $state(false);
	let edited = $state.raw<DmxLink>();
	function edit(link?: DmxEntry) {
		edited = link as DmxLink | undefined;
		editing = true;
	}
	async function change(action: Promise<void>) {
		await action;
		await read();
	}

	/** What a link does, by whether its lights are there, gone or not chosen. */
	const LABELS: Record<
		DmxLink['does'] | 'noPad',
		Record<'named' | 'gone' | 'none', (inputs: { name: string; pad: number }) => string>
	> = {
		press: {
			named: m.dmx_links_pad,
			gone: m.dmx_links_pad_gone,
			none: m.dmx_links_pad_none
		},
		noPad: {
			named: m.dmx_links_no_pad,
			gone: m.dmx_links_no_pad_gone,
			none: m.dmx_links_no_pad_none
		},
		color: {
			named: m.dmx_links_color,
			gone: m.dmx_links_color_gone,
			none: m.dmx_links_color_none
		},
		wash: {
			named: m.dmx_links_wash,
			gone: m.dmx_links_wash_gone,
			none: m.dmx_links_wash_none
		}
	};

	function aboutOf(link: DmxEntry) {
		if ('isBroken' in link) {
			const summary =
				link.reasons.length > 0
					? m.dmx_links_broken_why({ reasons: link.reasons.join('. ') })
					: m.dmx_links_broken_about();
			return { label: m.dmx_links_broken(), summary };
		}
		return { label: labelOf(link), summary: summaryOf(link), isOn: link.active };
	}
	function labelOf({ does, target, pad }: DmxLink): string {
		const name =
			target?.kind === 'venue'
				? ledfx.venue(target.id)?.name
				: target && ledfx.virtual(target.id)?.name;
		const which = name !== undefined ? 'named' : target ? 'gone' : 'none';
		const inputs = { name: name ?? '', pad: (pad ?? 0) + 1 };
		const form = does === 'press' && pad === undefined ? 'noPad' : does;
		return LABELS[form][which](inputs);
	}
	function summaryOf({ does, universe, channels }: DmxLink): string {
		const [first, second, third, fourth] = channels;
		if (does === 'press') return m.dmx_links_summary_press({ universe, channel: first! });
		if (does === 'color')
			return m.dmx_links_summary_color({ universe, red: first!, green: second!, blue: third! });
		return m.dmx_links_summary_wash({
			universe,
			dimmer: first!,
			red: second!,
			green: third!,
			blue: fourth!
		});
	}
</script>

<div class="panel">
	<div class="flex flex-wrap items-center justify-between gap-3 border-b p-4 md:px-5">
		{#if universes.length > 0}
			<StatusText tone="good" text={heard} />
		{:else}
			<StatusText tone="neutral" text={m.dmx_links_silent()} />
		{/if}
		<div class="flex items-center gap-3 text-sm">
			{m.dmx_links_has_lights()}
			<QuickSwitch
				name={m.dmx_links_has_lights()}
				isOn={integration.isDeskPaused !== true}
				turn={(on) => ledfx.api.setDeskPaused(integration.id, !on)}
			/>
		</div>
	</div>
	<ErrorText message={problem} class="p-4" />
	<LinkList
		{links}
		about={aboutOf}
		empty={m.dmx_links_empty()}
		turn={(link, active) => change(ledfx.api.setDmxLinkActive(integration.id, link.id, active))}
		{edit}
		remove={(link) => change(ledfx.api.removeDmxLink(integration.id, link.id))}
	/>
</div>
<DmxLinkDialog
	bind:open={editing}
	integration={integration.id}
	link={edited}
	save={(link) => change(ledfx.api.saveDmxLink(integration.id, { ...link, id: edited?.id }))}
/>

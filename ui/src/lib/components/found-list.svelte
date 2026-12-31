<!-- What LedFx found by itself and doesn't have yet. Nothing is added until somebody says so. -->
<script lang="ts">
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import { onDestroy, untrack } from 'svelte';
	import { SvelteMap, SvelteSet } from 'svelte/reactivity';
	import { toast } from 'svelte-sonner';
	import { searchEach } from '$lib/api/v2/jobs';
	import { pairingOf } from '$lib/api/v2/pairing';
	import type { HubTypeId } from '$lib/api/v2/schemas';
	import type { DeviceId, Offer } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { focusTitle } from '$lib/focus';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo, href, router } from '$lib/router.svelte';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { byName, firstNames, inWords } from '$lib/text';
	import BusyText from './busy-text.svelte';
	import ByItself from './by-itself.svelte';
	import FindPanel from './find-panel.svelte';
	import FoundDeviceRow from './found-device.svelte';
	import FoundRow from './found-row.svelte';
	import PairDialog from './pair-dialog.svelte';

	interface Props {
		/** Not there while LedFx has nothing to offer. */
		onlyOffers?: boolean;
		/** Only what is of this type. */
		type?: string;
		/** Told of each device that was added here. */
		onadded?: (id: DeviceId) => void;
		class?: string;
	}
	let { onlyOffers = false, type, onadded, class: className }: Props = $props();
	const ledfx = useLedFx();
	const { state: looking, reason, isSearching } = $derived(ledfx.onNetwork);

	/** Those that are being added, or were: they stay, with a link to what became of them. */
	const kept = new SvelteMap<string, Offer>();
	const isOffered = (offer: Offer) => !type || offer.type === type;
	const offers = $derived.by(() => {
		// One that was added can be offered again, for another reason: it has a new address.
		const now = ledfx.offers.filter(({ key, nextStep }) => nextStep !== 'add' || !kept.has(key));
		const rest = [...kept.values()].filter(({ key }) => !now.some((offer) => offer.key === key));
		const all = [...now, ...rest].filter(isOffered).toSorted(byName);
		return onlyOffers && !searched ? all.filter(({ key }) => asked.has(key)) : all;
	});
	let searched = $state(false);
	/** Above the devices, what comes later waits until somebody asks for it, or comes back. */
	const asked = new SvelteSet(untrack(() => ledfx.offers.map(({ key }) => key)));
	const waiting = $derived(
		onlyOffers && !searched
			? ledfx.offers.filter((offer) => isOffered(offer) && !asked.has(offer.key))
			: []
	);
	const ignored = $derived(
		ledfx.onNetwork.offers.filter((offer) => offer.isIgnored && isOffered(offer)).toSorted(byName)
	);
	let showsIgnored = $state(false);

	const names = (which: (type: (typeof ledfx.deviceTypes)[number]) => boolean) =>
		inWords(
			ledfx.deviceTypes
				.filter(which)
				.toSorted(byName)
				.map(({ name }) => name)
		);
	const about = $derived(
		looking === 'off' || looking === 'offline'
			? m.found_list_about_off({ names: names((type) => type.findsItself) })
			: m.found_list_about({ names: names((type) => type.findsItself) })
	);
	const hints = $derived(
		ledfx.deviceTypes.flatMap(({ name, hasToBeOn }) =>
			hasToBeOn ? [m.found_list_has_to_be_on({ name, text: hasToBeOn })] : []
		)
	);

	const searchable = $derived(ledfx.deviceTypes.filter(({ discoverable }) => discoverable));
	let failures = $state.raw<string[]>([]);
	/** LedFx, or somebody here, has looked. */
	const hasLooked = $derived(searched || looking === 'listening' || offers.length > 0);
	const page = new AbortController();
	onDestroy(() => page.abort());

	/** What it finds comes into LedFx's own list. */
	async function search() {
		failures = [];
		searched = true;
		await searchEach(
			searchable,
			({ id }) => ledfx.api.searchDevices(id, page.signal),
			({ name }, reason) => (failures = [...failures, m.shared_reason({ name, reason })])
		);
		await ledfx.refresh('onNetwork');
	}

	async function ignore({ key, name }: Offer) {
		await ledfx.api.ignoreOffer(key, true);
		kept.delete(key);
		void focusTitle();
		toast(m.found_list_ignored({ name }), {
			action: {
				label: m.action_undo(),
				onClick: () => void offerAgain(key)
			}
		});
	}
	const offerAgain = (key: string) =>
		attempt(m.found_list_offer_failed(), () => ledfx.api.ignoreOffer(key, false));

	const addable = $derived(
		offers.filter(({ key, nextStep }) => nextStep === 'add' && !kept.has(key))
	);
	const rows = $state<Record<string, FoundDeviceRow | undefined>>({});
	let addingAll = $state(false);
	/** How many the button offers. Each leaves the list once it is added, so not while that goes on. */
	let offered = $state(0);
	/** One after another: each that can't be added says why in its row. */
	async function addAll() {
		offered = addable.length;
		addingAll = true;
		for (const { key } of addable) await rows[key]?.press();
		addingAll = false;
	}

	let pairing = $state<PairDialog>();
	/** Its page lists what is behind it. */
	async function choose({ type, config }: Offer) {
		const from = router.current;
		const id = await ledfx.api.addHub(type as HubTypeId, config);
		goTo({ name: 'hub', id }, { from });
	}

	async function move({ key, id, address, name }: Offer) {
		await ledfx.api.updateDevice(id!, { ip_address: address });
		kept.delete(key);
		await ledfx.refresh('onNetwork');
		void focusTitle();
		toast.success(m.found_list_moved_done({ name }));
	}

	let box = $state<ByItself>();
	const place = ({ address, count }: Offer) =>
		[
			address ?? m.find_devices_plugged_in(),
			...(count === null ? [] : [m.found_list_devices({ count })])
		].join(' · ');
	const kindOf = ({ type }: Offer) => (ledfx.hubType(type) ?? ledfx.deviceType(type))?.name;
	const nameOf = ({ id, name }: Offer) => (id && ledfx.device(id)?.name) || name;
</script>

{#snippet offNote()}
	<ParaglideMessage message={m.found_list_off}>
		{#snippet link({ children })}
			<a href={href({ name: 'settings' })} class="text-link">{@render children?.()}</a>
		{/snippet}
	</ParaglideMessage>
{/snippet}

<ByItself
	when={waiting.length > 0}
	says={m.found_list_more({
		names: firstNames(
			waiting.map(({ name }) => name),
			2
		)
	})}
	action={{
		label: m.action_show(),
		onClick: () => {
			waiting.forEach(({ key }) => asked.add(key));
			box!.show();
		}
	}}
/>
{#if onlyOffers}
	<ByItself bind:this={box} when={offers.length > 0}>{@render list()}</ByItself>
{:else}
	{@render list()}
{/if}

{#snippet list()}
	<div class={['min-w-0', className]}>
		<FindPanel
			title={m.found_list_title()}
			{about}
			nothing={m.found_list_nothing()}
			{hints}
			note={looking === 'off' ? offNote : looking === 'offline' ? undefined : reason}
			found={hasLooked ? offers : undefined}
			{failures}
			isSearching={isSearching || looking === 'starting'}
			keyOf={({ key }) => key}
			{search}
			isAside
			isShort={onlyOffers}
		>
			{#snippet row(offer)}
				{#if offer.nextStep === 'add'}
					<FoundDeviceRow
						bind:this={rows[offer.key]}
						device={offer}
						facts={place(offer)}
						showsKind
						{onadded}
						ignore={() => ignore(offer)}
						keep={(is) => (is ? kept.set(offer.key, offer) : kept.delete(offer.key))}
					/>
				{:else if offer.nextStep === 'change_address'}
					<FoundRow
						name={nameOf(offer)}
						kind={kindOf(offer)}
						facts={m.found_list_moved({ address: offer.address! })}
						action={m.found_list_use_address()}
						add={() => move(offer)}
						ignore={() => ignore(offer)}
					/>
				{:else}
					<FoundRow
						name={offer.name}
						kind={kindOf(offer)}
						facts={place(offer)}
						action={offer.nextStep === 'pair' ? m.found_list_set_up() : m.found_list_choose()}
						add={offer.nextStep === 'pair'
							? async () => pairing!.pair(pairingOf(offer))
							: () => choose(offer)}
						ignore={() => ignore(offer)}
					/>
				{/if}
			{/snippet}
			{#snippet footer()}
				{#if !onlyOffers || addable.length > 1 || addingAll}
					<!-- Its room is there before it. -->
					<Button
						class={['mt-3', addable.length < 2 && !addingAll && 'invisible']}
						disabled={addingAll}
						onclick={addAll}
					>
						<BusyText
							busy={addingAll}
							text={m.found_list_add_all({ count: addingAll ? offered : addable.length })}
							meanwhile={m.found_row_adding()}
						/>
					</Button>
				{/if}
				{#if ignored.length > 0}
					<div class="mt-3 border-t pt-3 text-sm">
						<button
							type="button"
							class="text-link"
							aria-expanded={showsIgnored}
							onclick={() => (showsIgnored = !showsIgnored)}
						>
							{showsIgnored
								? m.found_list_hide_ignored()
								: m.found_list_show_ignored({ count: ignored.length })}
						</button>
						{#if showsIgnored}
							<ul class="mt-2 divide-y" aria-label={m.found_list_ignored_title()}>
								{#each ignored as offer (offer.key)}
									<FoundRow
										name={offer.name}
										kind={kindOf(offer)}
										facts={offer.address ? place(offer) : m.found_list_not_heard()}
										action={m.found_list_offer_again()}
										add={() => ledfx.api.ignoreOffer(offer.key, false)}
									/>
								{/each}
							</ul>
						{/if}
					</div>
				{/if}
			{/snippet}
		</FindPanel>
	</div>
{/snippet}
<PairDialog bind:this={pairing} />

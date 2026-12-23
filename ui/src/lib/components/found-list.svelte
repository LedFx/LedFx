<!-- What LedFx found by itself and doesn't have yet. Nothing is added until somebody says so. -->
<script lang="ts">
	import { onDestroy } from 'svelte';
	import { SvelteMap } from 'svelte/reactivity';
	import { toast } from 'svelte-sonner';
	import { searchEach } from '$lib/api/v2/jobs';
	import type { Offer } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { focusTitle } from '$lib/focus';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { byName, inWords } from '$lib/text';
	import FindPanel from './find-panel.svelte';
	import FoundDeviceRow from './found-device.svelte';
	import FoundRow from './found-row.svelte';

	interface Props {
		/** Not there while LedFx has nothing to offer. */
		onlyOffers?: boolean;
		class?: string;
	}
	let { onlyOffers = false, class: className }: Props = $props();
	const ledfx = useLedFx();
	const { state: looking, reason, isSearching } = $derived(ledfx.onNetwork);

	/** Those that are being added, or were: they stay, with a link to what became of them. */
	const kept = new SvelteMap<string, Offer>();
	const offers = $derived.by(() => {
		// One that was added can be offered again, for another reason: it has a new address.
		const now = ledfx.offers.filter(({ key, nextStep }) => nextStep !== 'add' || !kept.has(key));
		const rest = [...kept.values()].filter(({ key }) => !now.some((offer) => offer.key === key));
		return [...now, ...rest].toSorted(byName);
	});
	const ignored = $derived(ledfx.onNetwork.offers.filter(({ isIgnored }) => isIgnored));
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

	/** Those whose search needs nothing typed. */
	const searchable = $derived(
		ledfx.deviceTypes.filter((type) => type.discoverable && !type.search)
	);
	let failures = $state.raw<string[]>([]);
	let searched = $state(false);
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
			({ id }) => ledfx.api.findDevices(id, () => {}, page.signal),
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
	/** One after another: each that can't be added says why in its row. */
	async function addAll() {
		addingAll = true;
		for (const { key } of addable) await rows[key]?.press();
		addingAll = false;
	}

	async function move({ key, id, address, name }: Offer) {
		await ledfx.api.updateDevice(id!, { ip_address: address });
		kept.delete(key);
		await ledfx.refresh('onNetwork');
		void focusTitle();
		toast.success(m.found_list_moved_done({ name }));
	}

	const place = ({ address, count }: Offer) =>
		[
			address ?? m.find_devices_plugged_in(),
			...(count === null ? [] : [m.found_list_devices({ count })])
		].join(' · ');
	const nameOf = ({ id, name }: Offer) => (id && ledfx.device(id)?.name) || name;
</script>

{#if !onlyOffers || offers.length > 0}
	<div class={['min-w-0', className]}>
		<FindPanel
			title={m.found_list_title()}
			{about}
			nothing={m.found_list_nothing()}
			{hints}
			note={looking === 'off' ? m.found_list_off() : looking === 'offline' ? undefined : reason}
			found={hasLooked ? offers : undefined}
			{failures}
			isSearching={isSearching || looking === 'starting'}
			keyOf={({ key }) => key}
			{search}
			isAside
		>
			{#snippet row(offer)}
				{#if offer.nextStep === 'add'}
					<FoundDeviceRow
						bind:this={rows[offer.key]}
						device={offer}
						showsKind
						ignore={() => ignore(offer)}
						keep={(is) => (is ? kept.set(offer.key, offer) : kept.delete(offer.key))}
					/>
				{:else if offer.nextStep === 'change_address'}
					<FoundRow
						name={nameOf(offer)}
						kind={ledfx.deviceType(offer.type)?.name}
						address={m.found_list_moved({ address: offer.address! })}
						action={m.found_list_use_address()}
						add={() => move(offer)}
						ignore={() => ignore(offer)}
					/>
				{:else}
					<FoundRow
						name={offer.name}
						kind={ledfx.deviceType(offer.type)?.name}
						address={place(offer)}
						action={offer.nextStep === 'pair' ? m.found_list_set_up() : m.found_list_choose()}
						add={href({ name: 'add-device', type: offer.type })}
						ignore={() => ignore(offer)}
					/>
				{/if}
			{/snippet}
			{#snippet footer()}
				{#if addable.length > 1 || addingAll}
					<Button class="mt-3" disabled={addingAll} onclick={addAll}>
						{addingAll ? m.found_row_adding() : m.found_list_add_all({ count: addable.length })}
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
										kind={ledfx.deviceType(offer.type)?.name}
										address={offer.address ? place(offer) : m.found_list_not_heard()}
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
{/if}

<!-- Pairs with a bridge or a light: says what to press, and leads to its page. -->
<script lang="ts">
	import { onDestroy } from 'svelte';
	import type { HubId } from '$lib/api/types';
	import type { NewPairing, Paired } from '$lib/api/v2/pairing';
	import { Button } from '$lib/components/ui/button';
	import * as Dialog from '$lib/components/ui/dialog';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo, type Address } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { Submission } from '$lib/state/submission.svelte';
	import ErrorText from './error-text.svelte';

	const ledfx = useLedFx();
	let open = $state(false);
	let last: HubId | NewPairing | undefined;
	/** Of this pairing: one that was cancelled can still end after the next one has begun. */
	let submission = $state.raw(new Submission());
	let whatToDo = $state<string>();
	let pairing = new AbortController();
	/** Until LedFx has begun, and this is open. */
	let beginning: Promise<void> | undefined;

	/**
	 * With a hub that LedFx has, or something new. Resolves when LedFx has begun, and this is open.
	 * Throws when it can't, such as with half an address. A press before that begins no second one,
	 * which nothing here could cancel.
	 */
	export function pair(target: HubId | NewPairing): Promise<void> {
		if (beginning) return beginning;
		const mine = begin(target).finally(() => {
			if (beginning === mine) beginning = undefined;
		});
		return (beginning = mine);
	}
	function begin(target: HubId | NewPairing): Promise<void> {
		last = target;
		const { signal } = (pairing = new AbortController());
		whatToDo = undefined;
		const current = (submission = new Submission());
		return new Promise((begun, refused) => {
			void current.run(async () => {
				try {
					const paired = await ledfx.api.pair(
						target,
						(words) => {
							open = true;
							whatToDo = words;
							begun();
						},
						signal
					);
					if (paired) {
						open = false;
						goTo(pageOf(paired));
					}
					begun();
				} catch (error) {
					refused(error); // nobody hears it any more once it had begun
					throw error;
				}
			});
		});
	}
	function pageOf(paired: Paired): Address {
		if ('hub' in paired) return { name: 'hub', id: paired.hub };
		const { device, light } = paired;
		return light ? { name: 'light', id: light } : { name: 'device', id: device };
	}
	const cancel = () => {
		open = false;
		pairing.abort();
		beginning = undefined;
	};
	// A later press of the button would let LedFx in.
	onDestroy(() => pairing.abort());
</script>

<Dialog.Root bind:open={() => open, (isOpen) => isOpen || cancel()}>
	<Dialog.Content>
		<Dialog.Header>
			<Dialog.Title>{m.pair_title()}</Dialog.Title>
			<Dialog.Description>{m.pair_about()}</Dialog.Description>
		</Dialog.Header>
		<p role="status" class="flex min-h-11 items-center gap-3 text-base">
			{#if submission.busy}
				<span
					class="size-3 shrink-0 rounded-full bg-primary motion-safe:animate-pulse"
					aria-hidden="true"
				></span>
				{whatToDo ?? m.pair_asking()}
			{/if}
		</p>
		{#if !submission.busy}
			<ErrorText message={submission.problem} over={submission.over} />
		{/if}
		<Dialog.Footer>
			<Button variant="outline" size="lg" onclick={cancel}>
				{m.action_cancel()}
			</Button>
			{#if !submission.busy && submission.failed}
				<!-- Why it can't begin again shows here too. -->
				<Button size="lg" onclick={() => pair(last!).catch(() => {})}>
					{m.action_try_again()}
				</Button>
			{/if}
		</Dialog.Footer>
	</Dialog.Content>
</Dialog.Root>

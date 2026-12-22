<!-- Pairs with a bridge: says what to press, and leads to its page. -->
<script lang="ts">
	import { onDestroy } from 'svelte';
	import type { HubId } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import * as Dialog from '$lib/components/ui/dialog';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { Submission } from '$lib/state/submission.svelte';
	import ErrorText from './error-text.svelte';

	const ledfx = useLedFx();
	let open = $state(false);
	let bridge: HubId | { address: string } | undefined;
	/** Of this pairing: one that was cancelled can still end after the next one has begun. */
	let submission = $state.raw(new Submission());
	let whatToDo = $state<string>();
	let pairing = new AbortController();

	/**
	 * With one that LedFx has, or the address of a new one. Resolves when LedFx has begun, and this is
	 * open. Throws when it can't, such as with half an address.
	 */
	export function pair(target: HubId | { address: string }): Promise<void> {
		bridge = target;
		const { signal } = (pairing = new AbortController());
		whatToDo = undefined;
		const current = (submission = new Submission());
		return new Promise((begun, refused) => {
			void current.run(async () => {
				try {
					const id = await ledfx.api.pairHub(
						target,
						(words) => {
							open = true;
							whatToDo = words;
							begun();
						},
						signal
					);
					if (id) {
						open = false;
						goTo({ name: 'hub', id });
					}
					begun();
				} catch (error) {
					refused(error); // nobody hears it any more once it had begun
					throw error;
				}
			});
		});
	}
	const cancel = () => {
		open = false;
		pairing.abort();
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
		<ErrorText message={submission.busy ? undefined : submission.problem} />
		<Dialog.Footer>
			<Button variant="outline" size="lg" onclick={cancel}>
				{m.action_cancel()}
			</Button>
			{#if !submission.busy && submission.problem}
				<!-- Why it can't begin again shows here too. -->
				<Button size="lg" onclick={() => pair(bridge!).catch(() => {})}>
					{m.action_try_again()}
				</Button>
			{/if}
		</Dialog.Footer>
	</Dialog.Content>
</Dialog.Root>

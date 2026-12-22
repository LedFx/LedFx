<!-- Pairs with a bridge. It opens with the pairing under way, and says what to press. -->
<script lang="ts">
	import { untrack } from 'svelte';
	import type { Hub } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import * as Dialog from '$lib/components/ui/dialog';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { Submission } from '$lib/state/submission.svelte';
	import ErrorText from './error-text.svelte';

	/** One that LedFx has, or the address of a new one. Closed without. */
	let { target = $bindable() }: { target: Pick<Hub, 'id' | 'name'> | string | undefined } =
		$props();
	const ledfx = useLedFx();
	/** Of this pairing: one that was cancelled can still end after the next one has begun. */
	let submission = $state.raw(new Submission());
	let whatToDo = $state<string>();
	let pairing = new AbortController();

	async function pair() {
		const current = target!;
		const { signal } = (pairing = new AbortController());
		whatToDo = undefined;
		submission = new Submission();
		await submission.run(async () => {
			const id = await ledfx.api.pairHub(
				typeof current === 'string' ? { type: 'hue', address: current } : current.id,
				(words) => (whatToDo = words),
				signal
			);
			if (!id) return;
			target = undefined;
			goTo({ name: 'hub', id });
		});
	}
	$effect(() => {
		if (!target) return;
		untrack(() => void pair());
		// Also when the page is left: a later press of the button would let LedFx in.
		return () => pairing.abort();
	});
</script>

<Dialog.Root bind:open={() => target !== undefined, (isOpen) => isOpen || (target = undefined)}>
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
			<Button variant="outline" size="lg" onclick={() => (target = undefined)}>
				{m.action_cancel()}
			</Button>
			{#if !submission.busy && submission.problem}
				<Button size="lg" onclick={pair}>{m.action_try_again()}</Button>
			{/if}
		</Dialog.Footer>
	</Dialog.Content>
</Dialog.Root>

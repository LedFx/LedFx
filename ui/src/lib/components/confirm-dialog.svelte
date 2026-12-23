<!-- Asks before it does something. Stays open, with the reason, when LedFx refuses. -->
<script lang="ts">
	import { onDestroy, type Snippet } from 'svelte';
	import { Button } from '$lib/components/ui/button';
	import * as Dialog from '$lib/components/ui/dialog';
	import { keepFocus } from '$lib/focus';
	import { m } from '$lib/paraglide/messages.js';
	import { Submission } from '$lib/state/submission.svelte';
	import ErrorText from './error-text.svelte';

	interface Props {
		open: boolean;
		title: string;
		description: string;
		/** What the button says. */
		action?: string;
		/** What the way out says, where "Cancel" would sound like taking something back. */
		cancel?: string;
		/** Red, unless it can be undone. */
		variant?: 'destructive' | 'default';
		canConfirm?: boolean;
		confirm: () => Promise<void>;
		/** Once it has faded. */
		onclosed?: () => void;
		/** What else happens, or has to be chosen. */
		children?: Snippet;
	}
	let {
		open = $bindable(),
		title,
		description,
		action = m.action_remove(),
		cancel = m.action_cancel(),
		variant = 'destructive',
		canConfirm = true,
		confirm,
		// What was removed often had the button that opened this.
		onclosed = keepFocus,
		children
	}: Props = $props();

	const submission = new Submission();
	/** Until it has faded. What is removed can take this with it before that. */
	let isUp = false;
	/** What had the focus may go only when LedFx has done it, after the dialog. */
	let isConfirmed = false;
	$effect(() => {
		if (open) isUp = true;
	});
	onDestroy(() => {
		if (isUp || isConfirmed) onclosed();
	});
</script>

<Dialog.Root
	bind:open
	onOpenChangeComplete={(isOpen) => {
		if (isOpen) return;
		isUp = false;
		submission.clear();
		onclosed();
	}}
>
	<Dialog.Content>
		<Dialog.Header>
			<Dialog.Title>{title}</Dialog.Title>
			<Dialog.Description>{description}</Dialog.Description>
		</Dialog.Header>
		{@render children?.()}
		<ErrorText message={submission.problem} />
		<Dialog.Footer>
			<Button variant="outline" size="lg" onclick={() => (open = false)}>
				{cancel}
			</Button>
			<Button
				{variant}
				size="lg"
				disabled={submission.busy || !canConfirm}
				onclick={async () => {
					isConfirmed = await submission.run(confirm);
					open = !isConfirmed;
				}}
			>
				{action}
			</Button>
		</Dialog.Footer>
	</Dialog.Content>
</Dialog.Root>

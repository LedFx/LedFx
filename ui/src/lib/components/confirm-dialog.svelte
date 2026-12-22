<!-- Asks before it does something. Stays open, with the reason, when LedFx refuses. -->
<script lang="ts">
	import type { Snippet } from 'svelte';
	import { Button } from '$lib/components/ui/button';
	import * as Dialog from '$lib/components/ui/dialog';
	import { m } from '$lib/paraglide/messages.js';
	import { Submission } from '$lib/state/submission.svelte';
	import ErrorText from './error-text.svelte';

	interface Props {
		open: boolean;
		title: string;
		description: string;
		/** What the button says. */
		action?: string;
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
		onclosed,
		children
	}: Props = $props();

	const submission = new Submission();
</script>

<Dialog.Root
	bind:open
	onOpenChangeComplete={(isOpen) => {
		if (isOpen) return;
		submission.clear();
		onclosed?.();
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
				onclick={async () => (open = !(await submission.run(confirm)))}
			>
				{action}
			</Button>
		</Dialog.Footer>
	</Dialog.Content>
</Dialog.Root>

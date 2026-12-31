<!-- Asks for a name. Stays open, with the reason, when LedFx refuses it. -->
<script lang="ts">
	import type { Snippet } from 'svelte';
	import { Button } from '$lib/components/ui/button';
	import * as Dialog from '$lib/components/ui/dialog';
	import { Input } from '$lib/components/ui/input';
	import { Label } from '$lib/components/ui/label';
	import { m } from '$lib/paraglide/messages.js';
	import { Submission } from '$lib/state/submission.svelte';
	import { isSameName } from '$lib/text';
	import BusyText from './busy-text.svelte';

	interface Props {
		open: boolean;
		title: string;
		description?: string;
		initial?: string;
		/** What to know about this name before saving. */
		noteOn?: (name: string) => string | undefined;
		/** Names that can't be used again. */
		taken?: string[];
		/** Why it can't be saved yet, once it has a name. */
		missing?: string;
		/** An empty name means something too, such as "as it was". */
		optional?: boolean;
		maxlength?: number;
		/** What the button says, which can depend on the name. */
		action?: string | ((name: string) => string);
		save: (name: string) => Promise<void>;
		/** Once it has faded, saved or not. */
		onclosed?: () => void;
		/** More to choose, below the name. */
		children?: Snippet;
	}
	let {
		open = $bindable(),
		title,
		description,
		initial = '',
		noteOn,
		taken = [],
		missing,
		optional = false,
		maxlength,
		action = m.action_save(),
		save,
		onclosed,
		children
	}: Props = $props();

	const uid = $props.id();
	let typed = $state<string>();
	const submission = new Submission();
	const name = $derived(typed ?? initial);
	$effect(() => {
		if (open) submission.startOver();
	});
	/** From "Save" until it has faded: what is saved meanwhile has this very name. */
	let saved = $state<string>();
	const isTaken = $derived(name !== saved && taken.some((each) => isSameName(each, name)));
	const note = $derived.by(() => {
		if (isTaken) return m.shared_name_taken();
		if (missing && name.trim()) return missing;
		return noteOn?.(name.trim());
	});

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		saved = name;
		if (await submission.run(() => save(name.trim()))) open = false;
		else saved = undefined;
	}
	/** Once closed, so that nothing changes while it fades. */
	function reset() {
		typed = saved = undefined;
		submission.clear();
		onclosed?.();
	}
</script>

<Dialog.Root bind:open onOpenChangeComplete={(isOpen) => !isOpen && reset()}>
	<Dialog.Content>
		<form onsubmit={submit} class="contents">
			<Dialog.Header>
				<Dialog.Title>{title}</Dialog.Title>
				{#if description}<Dialog.Description>{description}</Dialog.Description>{/if}
			</Dialog.Header>
			<div class="grid gap-2">
				<Label for="{uid}-name">{m.shared_name()}</Label>
				<Input
					id="{uid}-name"
					bind:value={() => name, (value) => (typed = value)}
					autocomplete="off"
					{maxlength}
					aria-describedby="{uid}-note"
					aria-invalid={submission.problem ? true : undefined}
				/>
				<p id="{uid}-note" class="min-h-5 text-sm text-muted-foreground" role="status">
					{#if submission.problem}
						<span class="font-medium text-destructive">{submission.problem}</span>
					{:else}
						{note ?? ''}
					{/if}
				</p>
			</div>
			{@render children?.()}
			<Dialog.Footer>
				<Button variant="outline" size="lg" onclick={() => (open = false)}>
					{m.action_cancel()}
				</Button>
				<Button
					type="submit"
					size="lg"
					disabled={submission.busy ||
						Boolean(missing) ||
						isTaken ||
						(!optional && name.trim() === '')}
				>
					<BusyText
						busy={submission.busy}
						text={typeof action === 'function' ? action(name.trim()) : action}
						meanwhile={m.action_saving()}
					/>
				</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>

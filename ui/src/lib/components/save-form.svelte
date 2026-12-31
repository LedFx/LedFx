<!-- A panel whose changes are saved together. Shows why LedFx refused them. -->
<script lang="ts">
	import { onMount, tick, type Snippet } from 'svelte';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import type { Submission } from '$lib/state/submission.svelte';
	import { watchUnsaved } from '$lib/state/unsaved';
	import BusyText from './busy-text.svelte';
	import ErrorText from './error-text.svelte';

	interface Props {
		label: string;
		/** What the button says. */
		action?: string;
		submission: Submission;
		/** A reason that isn't shown beside a setting. */
		problem?: string;
		/** There is something to save. */
		canSave: boolean;
		/** Something that leaving would lose, also when it can't be saved as it is. */
		isUnsaved?: boolean;
		/** What LedFx has changed under it. */
		isStale?: boolean;
		onsave: () => Promise<void>;
		/** Without it there is nothing to go back to. */
		ondiscard?: () => void;
		children: Snippet;
	}
	let {
		label,
		action = m.action_save(),
		submission,
		problem,
		canSave,
		isUnsaved = canSave,
		isStale = false,
		onsave,
		ondiscard,
		children
	}: Props = $props();

	/** Somebody types in a field that takes it when they leave it, so there may be something to save. */
	let isTyping = $state(false);

	let saving: Promise<void> | undefined;
	onMount(() =>
		watchUnsaved(
			() => isUnsaved || isTyping,
			() => saving
		)
	);

	let form: HTMLFormElement;
	let content: HTMLElement;
	/** Nothing can be changed meanwhile: it would be neither saved nor shown afterwards. */
	async function submit(event: SubmitEvent) {
		event.preventDefault();
		isTyping = false;
		if (!canSave) return; // what was typed is what was there
		const focused = document.activeElement;
		await (saving = onsave());
		await tick();
		const isLost = document.activeElement === document.body;
		if (isLost && focused instanceof HTMLElement && content.contains(focused)) focused.focus();
	}
</script>

<form
	bind:this={form}
	onsubmit={submit}
	oninput={() => (isTyping = true)}
	onfocusout={() => (isTyping = false)}
	novalidate
	tabindex="-1"
	aria-label={label}
	class="panel outline-none"
>
	<div bind:this={content} inert={submission.busy} class="p-4 md:p-5">{@render children()}</div>
	<!-- In sight while there is something to save, however long the form is. On a phone, above the menu. -->
	<div
		class={[
			'flex flex-wrap items-center gap-2 border-t p-4 md:px-5',
			(isUnsaved || isTyping) &&
				'sticky bottom-0 z-10 rounded-b-xl bg-card max-md:bottom-[calc(3.5rem+env(safe-area-inset-bottom))]'
		]}
	>
		<p role="status" class="w-full text-sm empty:hidden">
			{#if isStale}{m.save_form_changed_elsewhere()}{/if}
		</p>
		<ErrorText message={problem} over={submission.over} class="w-full" />
		<Button type="submit" size="lg" disabled={submission.busy || !(canSave || isTyping)}>
			<BusyText busy={submission.busy} text={action} meanwhile={m.action_saving()} />
		</Button>
		{#if ondiscard && isUnsaved}
			<Button
				variant="ghost"
				size="lg"
				disabled={submission.busy}
				onclick={() => {
					ondiscard();
					form.focus(); // this button goes
				}}
			>
				{m.save_form_discard()}
			</Button>
		{/if}
	</div>
</form>

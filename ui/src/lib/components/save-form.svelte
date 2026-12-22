<!-- A panel whose changes are saved together. Shows why LedFx refused them. -->
<script lang="ts">
	import { tick, type Snippet } from 'svelte';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import type { Submission } from '$lib/state/submission.svelte';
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
		onsave,
		ondiscard,
		children
	}: Props = $props();

	let content: HTMLElement;
	/** Nothing can be changed meanwhile: it would be neither saved nor shown afterwards. */
	async function submit(event: SubmitEvent) {
		event.preventDefault();
		const focused = document.activeElement;
		await onsave();
		await tick();
		const isLost = document.activeElement === document.body;
		if (isLost && focused instanceof HTMLElement && content.contains(focused)) focused.focus();
	}
</script>

<form onsubmit={submit} novalidate aria-label={label} class="panel">
	<div bind:this={content} inert={submission.busy} class="p-4 md:p-5">{@render children()}</div>
	<div class="flex flex-wrap items-center gap-2 border-t p-4 md:px-5">
		<ErrorText message={problem} class="w-full" />
		<Button type="submit" size="lg" disabled={submission.busy || !canSave}>
			{submission.busy ? m.action_saving() : action}
		</Button>
		{#if ondiscard && canSave}
			<Button variant="ghost" size="lg" disabled={submission.busy} onclick={ondiscard}>
				{m.save_form_discard()}
			</Button>
		{/if}
	</div>
</form>

<!-- Undo and Redo: two buttons, and Ctrl+Z and Ctrl+Shift+Z (or Ctrl+Y). -->
<script lang="ts">
	import RedoIcon from '@lucide/svelte/icons/redo-2';
	import UndoIcon from '@lucide/svelte/icons/undo-2';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';

	interface Props {
		canUndo: boolean;
		canRedo: boolean;
		undo: () => void;
		redo: () => void;
		/** What a press does, where the history can say it. */
		undoes?: string;
		redoes?: string;
		/** Nothing can be changed now. */
		busy?: boolean;
	}
	let { canUndo, canRedo, undo, redo, undoes, redoes, busy = false }: Props = $props();

	function keys(event: KeyboardEvent) {
		if (busy || !(event.ctrlKey || event.metaKey) || event.altKey) return;
		const key = event.key.toLowerCase();
		if (key !== 'z' && key !== 'y') return;
		// A field that is typed in has an undo of its own.
		const target = event.target as HTMLElement;
		if (target.matches('textarea, [contenteditable], input:not([type="radio"])')) return;
		// Nor does a dialog change what is behind it.
		if (target.closest('[aria-modal="true"]')) return;
		event.preventDefault();
		if (key === 'y' || event.shiftKey) redo();
		else undo();
	}
</script>

<svelte:window onkeydown={keys} />

<Button
	variant="ghost"
	class="size-10 md:h-9 md:w-auto"
	aria-label={undoes ?? m.action_undo()}
	title={undoes ?? (canUndo ? m.action_undo() : m.shared_nothing_to_undo())}
	disabled={!canUndo || busy}
	onclick={undo}
>
	<UndoIcon /><span class="hidden md:inline">{m.action_undo()}</span>
</Button>
<Button
	variant="ghost"
	class="size-10 md:h-9 md:w-auto"
	aria-label={redoes ?? m.action_redo()}
	title={redoes ?? (canRedo ? m.action_redo() : m.shared_nothing_to_redo())}
	disabled={!canRedo || busy}
	onclick={redo}
>
	<RedoIcon /><span class="hidden md:inline">{m.action_redo()}</span>
</Button>

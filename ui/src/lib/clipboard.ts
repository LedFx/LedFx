import { toast } from 'svelte-sonner';
import { m } from '$lib/paraglide/messages.js';

/** Copies a text. False when the browser doesn't let it. */
export async function copyText(text: string): Promise<boolean> {
	// Only pages on https or on localhost have it, and LedFx is mostly opened at its address on the network.
	if (navigator.clipboard) {
		return navigator.clipboard.writeText(text).then(
			() => true,
			() => false
		);
	}
	const area = document.createElement('textarea');
	area.value = text;
	const before = document.activeElement;
	// A dialog keeps the focus inside it, so from outside nothing could be selected.
	(before?.closest('[role="dialog"]') ?? document.body).append(area);
	area.select();
	const isCopied = document.execCommand('copy');
	area.remove();
	if (before instanceof HTMLElement) before.focus();
	return isCopied;
}

/** Copies a text, and a message says whether that worked. */
export async function copyAndTell(text: string): Promise<void> {
	if (await copyText(text)) toast.success(m.copy_button_done());
	else toast.error(m.copy_button_refused());
}

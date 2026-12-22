import { tick } from 'svelte';

/** Puts the focus on the page's title, when what had it is gone. */
export async function focusTitle(): Promise<void> {
	await tick();
	document.querySelector('h1')?.focus();
}

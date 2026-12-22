import { tick } from 'svelte';

/** Puts the focus on the page's title, when what had it is gone. */
export async function focusTitle(): Promise<void> {
	await tick();
	document.querySelector('h1')?.focus();
}

/** After a dialog, for when the button that opened it is gone. What is in it goes just after it closes. */
export async function keepFocus(goOn: () => unknown = focusTitle): Promise<void> {
	await new Promise(requestAnimationFrame);
	if (document.activeElement === document.body) goOn();
}

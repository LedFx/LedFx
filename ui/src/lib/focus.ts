import { tick } from 'svelte';

/** Puts the focus on the page's title, when what had it is gone. */
export async function focusTitle(options?: FocusOptions): Promise<void> {
	await tick();
	document.querySelector('h1')?.focus(options);
}

/** After a dialog, for when the button that opened it is gone. What is in it goes just after it closes. */
export async function keepFocus(goOn: () => unknown = focusTitle): Promise<void> {
	await new Promise(requestAnimationFrame);
	if (document.activeElement === document.body) goOn();
}

/**
 * For an `$effect.pre`, when a player changes: the button that has the focus may go with it. Then
 * the one that plays gets it, or the title when that went too.
 */
export function keepFocusIn(player: HTMLElement | undefined): void {
	if (!player?.contains(document.activeElement)) return;
	void keepFocus(() => {
		const play = player.isConnected && player.querySelector<HTMLElement>('[data-plays]');
		if (play) play.focus();
		else void focusTitle();
	});
}

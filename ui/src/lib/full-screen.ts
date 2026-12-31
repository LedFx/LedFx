// The pages with nothing but a picture. Another program, such as OBS, can show one by its link.
import { copyAndTell } from '$lib/clipboard';
import { goTo, href, type Address } from '$lib/router.svelte';

/** Of a light, or of everything that shows on a device. */
type PicturePage = Extract<Address, { name: 'full-screen' | 'device-full-screen' }>;

export function fillScreen(picture: PicturePage): void {
	// An iPhone can't: there the picture fills the window.
	document.documentElement.requestFullscreen?.().catch(() => {});
	goTo(picture);
}

export const copyLinkTo = (picture: PicturePage) =>
	copyAndTell(new URL(href(picture), location.href).href);

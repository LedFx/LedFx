// Whether somebody pressed something on this page to change an effect on a light. After a reload, from a
// bookmark or with Back, the editor opens without touching the light.
import type { Look } from './look';

interface Asked {
	/** What a new one begins with. Without it, it has no layers. */
	start?: Look;
}
let asked: (Asked & { where: string }) | undefined;

/** effect: none for a new one. */
export function askFor(light: string, effect = '', start?: Look): void {
	asked = { where: `${light} ${effect}`, ...(start && { start }) };
}

/** Only once: the next time the page opens, somebody has to ask again. */
export function takeAsked(light: string, effect = ''): Asked | undefined {
	const was = asked;
	asked = undefined;
	return was?.where === `${light} ${effect}` ? was : undefined;
}

// Whether somebody pressed something on this page to change an effect on a light. After a reload, from a
// bookmark or with Back, the editor opens without touching the light.
let asked: string | undefined;

/** effect: none for a new one. */
export function askFor(light: string, effect = ''): void {
	asked = `${light} ${effect}`;
}

/** Only once: the next time the page opens, somebody has to ask again. */
export function wasAskedFor(light: string, effect = ''): boolean {
	const is = asked === `${light} ${effect}`;
	asked = undefined;
	return is;
}

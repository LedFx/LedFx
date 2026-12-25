// The page before this one, which LedFx serves at classic/. All of this goes when that page does.
import { ROOT } from '$lib/api/address';

/** It asks for its scripts at the root, so in a folder of another server, as in Home Assistant, it is blank. */
export const HAS_CLASSIC_PAGE = ROOT === '';

/** The first part of its addresses for what is only there. It takes them in any case. */
const ONLY_THERE = ['visualiser', 'yzflow', 'reactflow', 'graph', 'user', 'connect'];

/** LedFx's page at callback/ leaves this in the tab (ledfx/web_pages.py). */
const LOGIN = 'ledfx-classic-login';

/** Where a visit that is meant for the classic page has to go, if this is one. */
export function classicAddress(hash: string, isThere = HAS_CLASSIC_PAGE): string | undefined {
	if (!isThere) return undefined;
	const section = hash.replace(/^#?\/?/, '').split(/[/?]/)[0]!;
	// Spotify sends people back to callback/. The classic page ends the login there, and then goes to
	// its integrations, which it still takes to be here.
	const afterLogin = cameFromLogin() && hash === '#/Integrations';
	return afterLogin || ONLY_THERE.includes(section.toLowerCase()) ? `classic/${hash}` : undefined;
}

/** Counts once: a later visit in the same tab is not part of the login. */
function cameFromLogin(): boolean {
	try {
		const came = sessionStorage.getItem(LOGIN) !== null;
		sessionStorage.removeItem(LOGIN);
		return came;
	} catch {
		return false; // Storage is off, so the classic page can't log in either.
	}
}

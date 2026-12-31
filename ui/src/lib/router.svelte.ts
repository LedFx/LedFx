// Routes live after the "#", because LedFx serves the UI at / only.
import type {
	DeviceId,
	HubId,
	IntegrationId,
	PlaylistId,
	VenueId,
	VirtualId
} from '$lib/api/types';
import { closeTopDialog } from '$lib/state/open-dialogs';
import { hasUnsaved, saved } from '$lib/state/unsaved';

export type Route =
	| { name: 'lights' }
	| { name: 'colors' }
	| { name: 'light'; id: VirtualId }
	| { name: 'light-settings'; id: VirtualId }
	| { name: 'light-layout'; id: VirtualId }
	| { name: 'full-screen'; id: VirtualId }
	| { name: 'own-effects'; id?: VirtualId }
	/** Without an effect: a new one. */
	| { name: 'effect-editor'; id: VirtualId; effect?: string }
	| { name: 'scenes' }
	| { name: 'playlist'; id: PlaylistId }
	| { name: 'venues' }
	| { name: 'venue'; id: VenueId }
	| { name: 'live' }
	| { name: 'audio' }
	| { name: 'now-playing' }
	| { name: 'sound-server'; id: string }
	| { name: 'add-sound-server'; type?: string }
	| { name: 'devices' }
	| { name: 'device'; id: DeviceId }
	| { name: 'device-full-screen'; id: DeviceId }
	| { name: 'hub'; id: HubId }
	| { name: 'add-device'; type?: string }
	| { name: 'explore' }
	| { name: 'settings' }
	| { name: 'log' }
	| { name: 'about' }
	| { name: 'licenses' }
	| { name: 'report-file' }
	| { name: 'integration'; id: IntegrationId }
	| { name: 'add-integration'; type?: string }
	| { name: 'not-found' };
export type Address = Exclude<Route, { name: 'not-found' }>;

/**
 * #/section, with a value for each of its params after it: #/section/param. An id can be any text, so what isn't an id never shares a section
 * with one: a device made by an older LedFx may be called "add".
 */
const PARAMS = ['id', 'type', 'effect'] as const;
const ROUTES: { name: Address['name']; section: string; params?: (typeof PARAMS)[number][] }[] = [
	{ name: 'lights', section: '' },
	{ name: 'colors', section: 'colors' },
	{ name: 'light', section: 'lights', params: ['id'] },
	{ name: 'light-settings', section: 'light-settings', params: ['id'] },
	{ name: 'light-layout', section: 'light-layout', params: ['id'] },
	{ name: 'full-screen', section: 'full-screen', params: ['id'] },
	{ name: 'own-effects', section: 'own-effects' },
	{ name: 'own-effects', section: 'own-effects', params: ['id'] },
	{ name: 'effect-editor', section: 'effect-editor', params: ['id'] },
	{ name: 'effect-editor', section: 'effect-editor', params: ['id', 'effect'] },
	{ name: 'scenes', section: 'scenes' },
	{ name: 'playlist', section: 'playlists', params: ['id'] },
	{ name: 'venues', section: 'pads' },
	{ name: 'venue', section: 'pads', params: ['id'] },
	{ name: 'live', section: 'live' },
	{ name: 'audio', section: 'audio' },
	{ name: 'now-playing', section: 'now-playing' },
	{ name: 'sound-server', section: 'sound-servers', params: ['id'] },
	{ name: 'add-sound-server', section: 'add-sound-server' },
	{ name: 'add-sound-server', section: 'add-sound-server', params: ['type'] },
	{ name: 'explore', section: 'explore' },
	{ name: 'settings', section: 'settings' },
	{ name: 'log', section: 'log' },
	{ name: 'about', section: 'about' },
	{ name: 'licenses', section: 'licenses' },
	{ name: 'report-file', section: 'report-file' },
	{ name: 'integration', section: 'integrations', params: ['id'] },
	{ name: 'add-integration', section: 'add-integration' },
	{ name: 'add-integration', section: 'add-integration', params: ['type'] },
	{ name: 'devices', section: 'devices' },
	{ name: 'device', section: 'devices', params: ['id'] },
	{ name: 'device-full-screen', section: 'device-full-screen', params: ['id'] },
	{ name: 'hub', section: 'hubs', params: ['id'] },
	{ name: 'add-device', section: 'add-device' },
	{ name: 'add-device', section: 'add-device', params: ['type'] }
];

/**
 * Where a bookmark of LedFx 2's page leads, by its section, which that page took in any case. What this
 * page has nothing for leads to the lights, as does a single light: LedFx 3 gave it another id.
 */
const OLD_SECTIONS: Record<string, 'lights' | 'scenes' | 'settings'> = {
	home: 'lights',
	devices: 'lights',
	device: 'lights',
	graph: 'lights',
	scenes: 'scenes',
	playlists: 'scenes',
	integrations: 'settings',
	connect: 'settings', // where a login of an integration ended
	settings: 'settings',
	visualiser: 'lights',
	reactflow: 'lights',
	yzflow: 'lights',
	user: 'lights',
	callback: 'lights'
};
/** These had more after the section, such as the light. */
const OLD_SECTIONS_WITH_MORE = ['device', 'graph', 'connect'];

export function parseRoute(hash: string): Route {
	try {
		const [section = '', ...values] = hash
			.replace(/^#?\/?/, '')
			.replace(/\?.*/, '') // Only LedFx 2's page had these: #/Settings?...
			.split('/')
			.map(decodeURIComponent);
		const route = ROUTES.find(
			({ section: each, params = [] }) => each === section && params.length === values.length
		);
		if (route && !values.includes('')) {
			const params = route.params?.map((param, at) => [param, values[at]]) ?? [];
			return { name: route.name, ...Object.fromEntries(params) } as Route;
		}
		const old = section.toLowerCase();
		// LedFx 2's page took a "/" at the end too.
		const isWhole = values.join('') === '' || OLD_SECTIONS_WITH_MORE.includes(old);
		if (Object.hasOwn(OLD_SECTIONS, old) && isWhole) return { name: OLD_SECTIONS[old]! };
	} catch {
		// Not percent-encoded text: no link of ours.
	}
	return { name: 'not-found' };
}

export function href(address: Address): string {
	const values: { name: string } & { [Param in (typeof PARAMS)[number]]?: string } = address;
	const given = PARAMS.filter((param) => values[param]);
	const { section, params = [] } = ROUTES.find(
		(each) => each.name === address.name && (each.params ?? []).length === given.length
	)!;
	return `#/${[section, ...params.map((param) => encodeURIComponent(values[param]!))].join('/')}`;
}

/** The pages that need nothing to be named. */
export const PLAIN_PAGES = ROUTES.filter(({ params }) => !params).map(({ name }) => name);

interface HowToGo {
	/** The page before it is no use to come back to, so nothing is asked. */
	replace?: boolean;
	/** router.current before something that took a while: whoever went elsewhere meanwhile stays there. */
	from?: Route;
}
export function goTo(address: Address, { replace = false, from }: HowToGo = {}): void {
	if (from && from !== router.current) return;
	if (replace) router.replace(address);
	else location.hash = href(address);
}

/** How long a step waits for a save before it asks: LedFx may never answer. */
const PATIENCE_MS = 5000;

/**
 * Back closes an open dialog first. Also keeps somebody on a page with unsaved changes. Each entry of
 * the history gets its place in it, so that a step that is refused can be taken back, which leaves
 * the history as it was.
 */
class Router {
	current = $state.raw<Route>(parseRoute(location.hash));
	/** A step that waits for an answer: how many entries it went. */
	leaving = $state<number>();
	#place: number = history.state?.place ?? 0;
	#hash = location.hash;
	#allowed = false;
	/** The step that the page is held for. A newer one takes its place. */
	#held?: object;
	/** While a step is taken back: the browser takes a moment. */
	#back?: { done: Promise<void>; isDone: () => void };

	constructor() {
		// Without the "?" that the service worker puts there to leave the page of LedFx 2.
		history.replaceState({ place: this.#place }, '', location.pathname + location.hash);
		window.addEventListener('popstate', () => this.#arrive());
		window.addEventListener('click', (event) => {
			// Following a link to this very page would take the entry's place away, in Firefox without telling.
			const link = event.target instanceof Element && event.target.closest('a');
			const opensElsewhere = event.ctrlKey || event.metaKey || event.shiftKey;
			if (link && link.href === location.href && !opensElsewhere) event.preventDefault();
		});
		window.addEventListener('beforeunload', (event) => {
			if (hasUnsaved()) event.preventDefault();
		});
	}

	replace(address: Address): void {
		// Else it would replace the page that somebody wants to go to.
		if (this.#back) return void this.#back.done.then(() => this.replace(address));
		history.replaceState(history.state, '', href(address));
		this.#show();
	}

	stay(): void {
		this.#held = undefined;
		this.leaving = undefined;
	}

	leave(): void {
		if (this.leaving === undefined) return;
		this.#allowed = true;
		history.go(this.leaving);
		this.stay();
	}

	/** Takes a step back until what is being saved is saved. Then it goes on, or asks what is to be lost. */
	async #hold(step: number): Promise<void> {
		const held = (this.#held = {});
		const ask = () => {
			if (this.#held === held) this.leaving = step;
		};
		let isDone = () => {};
		const done = new Promise<void>((resolve) => (isDone = resolve));
		this.#back = { done, isDone };
		history.go(-step);
		await done;
		const late = setTimeout(ask, PATIENCE_MS);
		await saved();
		clearTimeout(late);
		ask();
		if (this.#held === held && !hasUnsaved()) this.leave();
	}

	#arrive(): void {
		const isSame = location.hash === this.#hash;
		// An entry without a place is new, and comes after the one we were on. Or it is that one, when
		// somebody enters its address again.
		const place: number = history.state?.place ?? this.#place + (isSame ? 0 : 1);
		history.replaceState({ place }, '');
		const step = place - this.#place;
		if (!this.#allowed && step < 0 && closeTopDialog()) {
			history.go(-step);
		} else if (isSame) {
			// The same page, as after a step was taken back.
			this.#place = place;
			this.#back?.isDone();
			this.#back = undefined;
		} else if (!this.#allowed && step && hasUnsaved()) {
			void this.#hold(step);
		} else {
			this.#place = place;
			this.#held = undefined;
			this.#show();
		}
	}

	#show(): void {
		this.#allowed = false;
		this.leaving = undefined;
		this.#hash = location.hash;
		this.current = parseRoute(location.hash);
		window.scrollTo(0, 0);
	}
}

export const router = new Router();

import { untrack } from 'svelte';
import { toast } from 'svelte-sonner';
import { api } from '$lib/api/client';
import { messageOf } from '$lib/api/errors';
import { GAP, type DeviceId, type PatternPart, type Segment } from '$lib/api/types';
import { MOST_SEGMENTS } from '$lib/layout/layout';
import { m } from '$lib/paraglide/messages.js';
import { latest } from './latest';

/** One for each part in turn. White is what is pointed at. */
const COLOURS = ['#ff0000', '#00ff00', '#0000ff', '#00ffff', '#ff00ff', '#ffa500'];
const POINTED = '#ffffff';
/** LedFx ends a pattern by itself after this, should the page go without a word. */
const LASTS_S = 60;
const RENEW_MS = 20_000;

/**
 * Points out LEDs on the LEDs themselves: each part of a light has a colour, and what is pointed at is
 * white. It needs no light that is on, or even saved. Make one while a component is set up. It ends
 * with the component.
 */
export class LedPointer {
	/** What the user wants. */
	on = $state(false);
	#target = $state.raw<Segment>();
	#isAlone = $state(false);
	#parts: () => Segment[];
	#pixelsOf: (device: DeviceId) => number | undefined;

	#isRunning = false;
	/** What each device was told to show. */
	#shown: Record<DeviceId, string> = {};
	/** Not asked again until the user turns it on again: LedFx waits seconds for one that is offline. */
	#refused: DeviceId[] = [];

	constructor(parts: () => Segment[], pixelsOf: (device: DeviceId) => number | undefined) {
		this.#parts = parts;
		this.#pixelsOf = pixelsOf;
		$effect(() => {
			if (this.on) return untrack(() => this.#run());
		});
		$effect(() => {
			void this.#patterns;
			if (this.on) untrack(() => void this.#send());
		});
	}

	/** Nothing: only the parts, each in its colour. */
	show(target: Segment | undefined): void {
		this.#target = target;
		this.#isAlone = false;
	}

	/** All other LEDs of the light stay dark. */
	showAlone(target: Segment): void {
		this.#target = target;
		this.#isAlone = true;
	}

	/** What each device of the light shows. */
	#patterns = $derived.by((): [DeviceId, PatternPart[]][] => {
		const parts = this.#parts();
		const target = this.#target;
		const coloured = parts.map((part, at) => ({ part, color: COLOURS[at % COLOURS.length]! }));
		const all = [
			...(this.#isAlone ? [] : coloured).slice(0, MOST_SEGMENTS - 1),
			...(target ? [{ part: target, color: POINTED }] : [])
		];
		const devices = [...parts, ...(target ? [target] : [])].map(({ device_id }) => device_id);
		return devices
			.filter((id, at): id is DeviceId => id !== GAP && devices.indexOf(id) === at)
			.flatMap((id) => {
				const pixels = this.#pixelsOf(id);
				if (!pixels) return [];
				const shows = all
					.filter(({ part }) => part.device_id === id)
					// What is being edited can reach past the last LED, which LedFx refuses.
					.map(({ part: { start, end }, color }) => ({
						start,
						end: Math.min(end, pixels - 1),
						color
					}))
					.filter(({ start, end }) => start <= end);
				return [[id, shows]];
			});
	});

	#run(): () => void {
		this.#isRunning = true;
		this.#refused = [];
		const renewal = setInterval(() => {
			for (const id in this.#shown) this.#shown[id as DeviceId] = '';
			void this.#send();
		}, RENEW_MS);
		// A page that is being closed has no time to wait for its turn.
		const leave = () => Object.keys(this.#shown).forEach((id) => void this.#end(id as DeviceId));
		window.addEventListener('pagehide', leave);
		return () => {
			this.#isRunning = false;
			clearInterval(renewal);
			window.removeEventListener('pagehide', leave);
			void this.#send();
		};
	}

	#end(id: DeviceId): Promise<void> {
		delete this.#shown[id];
		return api.endPattern(id).catch(() => {}); // it ends by itself then
	}

	/** One request at a time for a device while something moves, and the last one counts. */
	#send = latest(async () => {
		const wanted = this.#isRunning ? this.#patterns : [];
		const isWanted = (id: string) => wanted.some(([device]) => device === id);
		await Promise.all([
			...Object.keys(this.#shown)
				.filter((id) => !isWanted(id))
				.map((id) => this.#end(id as DeviceId)),
			...wanted.map(([id, parts]) => this.#show(id, parts))
		]);
		const isHopeless = wanted.length > 0 && wanted.every(([id]) => this.#refused.includes(id));
		if (this.#isRunning && isHopeless) this.on = false;
	});

	async #show(id: DeviceId, parts: PatternPart[]): Promise<void> {
		const shows = JSON.stringify(parts);
		if (this.#refused.includes(id) || this.#shown[id] === shows) return;
		this.#shown[id] = shows;
		try {
			await api.showPattern(id, parts, LASTS_S);
		} catch (error) {
			this.#refused.push(id);
			if (this.#isRunning) {
				toast.error(m.led_pointer_failed(), { description: messageOf(error) });
			}
		}
	}
}

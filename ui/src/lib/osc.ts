// What sends OSC messages to LedFx: which button or fader somebody uses now, and its range.

/** What a button or a fader can do. */
export type OscDoes =
	'scene' | 'playlist' | 'next' | 'stop' | 'off' | 'pad' | 'brightness' | 'slider';

interface Came {
	message: string;
	/** When it came last, in milliseconds. Only compared with each other: it is LedFx's clock. */
	at: number;
	times: number;
}

/** A message that comes again within this comes by itself, as a clock does, or its fader still moves. */
const QUIET_MS = 2000;

/** Finds the button or fader that somebody uses, among all that LedFx hears from now on. */
export class Finder {
	#before: ReadonlyMap<string, Came> | undefined;
	readonly #used = new Set<string>();
	readonly #others = new Set<string>();

	/** The messages that came meanwhile, and that nobody seems to send. */
	get byThemselves(): string[] {
		return [...this.#others];
	}

	/** heard: newest first. What was there the first time is not what somebody uses. */
	used(heard: readonly Came[]): string | undefined {
		const before = this.#before;
		this.#before = new Map(heard.map((each) => [each.message, each]));
		if (!before) return undefined;
		let found: string | undefined;
		for (const { message, at, times } of heard.toReversed()) {
			const last = before.get(message);
			if (last?.times === times) continue;
			if (!last || at - last.at > QUIET_MS) {
				this.#used.add(message);
				found ??= message;
			} else if (!this.#used.has(message)) this.#others.add(message);
		}
		return found;
	}
}

export interface OscRange {
	/** What a fader sends at its bottom. It can be more than at its top. */
	atBottom: number;
	atTop: number;
}

/** What faders send at their top, in the programs that there are. */
const TOPS = [1, 100, 127, 255];

/** The range of a fader, from the lowest and the highest that it sent. */
export function rangeOf(low: number, high: number): OscRange {
	// A volume in decibels goes up to 0, and a pan from -1 to 1.
	if (low < 0 && high > low) return { atBottom: low, atTop: high };
	return { atBottom: Math.min(0, low), atTop: TOPS.find((top) => high <= top) ?? high };
}

/** Where in its range a fader is, from 0 to 1. */
export const shareOf = (value: number, { atBottom, atTop }: OscRange) =>
	Math.min(1, Math.max(0, (value - atBottom) / (atTop - atBottom)));

const FADER: ReadonlySet<OscDoes | undefined> = new Set<OscDoes>(['brightness', 'slider']);
export const isForFader = (does: OscDoes | undefined) => FADER.has(does);

interface Moves {
	/** Not chosen yet. */
	does?: OscDoes;
	light: string | null;
	slider?: { setting: string; effect: string | null };
}

/** Whether these two can't both be on one button or fader: a button does one thing, and a fader none twice. */
export function isInTheWay(one: Moves, other: Moves): boolean {
	if (one.does === undefined) return !isForFader(other.does);
	if (!isForFader(one.does) || !isForFader(other.does)) return true;
	return (
		one.does === other.does &&
		one.light === other.light &&
		one.slider?.setting === other.slider?.setting &&
		one.slider?.effect === other.slider?.effect
	);
}

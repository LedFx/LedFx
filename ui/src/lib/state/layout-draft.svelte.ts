import type { DeviceId, Segment, Virtual } from '$lib/api/types';
import { fromSegments, pictureOf, segmentsOf, type Block, type Layout } from '$lib/layout/layout';
import { fit, sized, swap } from '$lib/layout/change';
import { isSameList } from './list-draft.svelte';

/** What LedFx stores of a layout. */
interface Stored {
	rows: number;
	segments: Segment[];
}
const rowsOf = (light: Virtual) => Number(light.config.rows ?? 1);
const isSame = (one: Stored, other: Stored) =>
	one.rows === other.rows && isSameList(one.segments, other.segments);

/** A layout that is edited in place and saved as a whole. Until it changes it is what LedFx has. */
export class LayoutDraft {
	#light: () => Virtual;
	#countOf: (device: DeviceId) => number | undefined;
	/** What was stored when the first change was made. */
	#base = $state.raw<Stored>({ rows: 1, segments: [] });
	#edited = $state.raw<Layout>();
	#past = $state.raw<Layout[]>([]);

	constructor(light: () => Virtual, countOf: (device: DeviceId) => number | undefined) {
		this.#light = light;
		this.#countOf = countOf;
	}

	#stored = $derived.by(() => {
		const { segments, config } = this.#light();
		return fromSegments(segments, Number(config.rows ?? 1));
	});
	current = $derived.by(() => this.#edited ?? this.#stored);
	isChanged = $derived.by(() => this.#edited !== undefined);
	canUndo = $derived.by(() => this.#past.length > 0);
	/** LedFx got something else meanwhile, which saving would replace. */
	isStale = $derived.by(() => {
		if (!this.#edited) return false;
		const now = this.#now();
		if (isSame(now, this.#base)) return false;
		// One's own change on its way is what LedFx has, too.
		const { places } = pictureOf(this.#edited, this.#countOf);
		const own = { rows: this.#edited.down, segments: segmentsOf(this.#edited, places) };
		return !isSame(now, own);
	});

	#now(): Stored {
		const light = this.#light();
		return { rows: rowsOf(light), segments: light.segments };
	}

	/** goesOn: part of the change before it, such as the next step while something is dragged. */
	change(blocks: Block[], { goesOn = false } = {}): void {
		this.#set(sized(this.current, blocks), goesOn);
	}
	changeBlock(at: number, block: Block, options?: { goesOn?: boolean }): void {
		this.change(swap(this.current.blocks, at, block), options);
	}
	/** Also cuts off empty edges. */
	fit(): void {
		this.#set(fit(this.current), false);
	}
	#set(layout: Layout, goesOn: boolean): void {
		if (!this.#edited) this.#base = this.#now();
		if (!goesOn) this.#past = [...this.#past, this.current];
		this.#edited = layout;
	}
	undo(): void {
		const before = this.#past.at(-1);
		this.#past = this.#past.slice(0, -1);
		this.#edited = this.#past.length > 0 ? before : undefined;
	}
	discard(): void {
		this.#edited = undefined;
		this.#past = [];
	}
}

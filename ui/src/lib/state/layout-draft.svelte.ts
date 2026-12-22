import type { Virtual } from '$lib/api/types';
import { fromSegments, type Block, type Layout } from '$lib/layout/layout';
import { fit, sized, swap } from '$lib/layout/change';

/** A layout that is edited in place and saved as a whole. Until it changes it is what LedFx has. */
export class LayoutDraft {
	#light: () => Virtual;
	#edited = $state.raw<Layout>();
	#past = $state.raw<Layout[]>([]);

	constructor(light: () => Virtual) {
		this.#light = light;
	}

	#stored = $derived.by(() => {
		const { segments, config } = this.#light();
		return fromSegments(segments, Number(config.rows ?? 1));
	});
	current = $derived.by(() => this.#edited ?? this.#stored);
	isChanged = $derived.by(() => this.#edited !== undefined);
	canUndo = $derived.by(() => this.#past.length > 0);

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

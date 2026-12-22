/**
 * A list that is edited in place and saved as a whole. Until something changes it shows what is stored.
 * The key stays with an item when it moves, so that the focus does too.
 */
export class ListDraft<Item extends object> {
	#stored: () => Item[];
	#edited = $state<(Item & { key: number })[]>();

	constructor(stored: () => Item[]) {
		this.#stored = stored;
	}

	items = $derived.by(() => this.#edited ?? this.#stored().map((item, key) => ({ ...item, key })));
	isChanged = $derived.by(() => this.#edited !== undefined);

	set(at: number, changes: Partial<Item>): void {
		this.#edit((items) => Object.assign(items[at]!, changes));
	}
	add(item: Item): void {
		this.#edit((items) =>
			items.push({ ...item, key: Math.max(-1, ...items.map(({ key }) => key)) + 1 })
		);
	}
	remove(at: number): void {
		this.#edit((items) => items.splice(at, 1));
	}
	/** by: -1 is up, 1 is down. */
	move(at: number, by: -1 | 1): void {
		this.#edit((items) => items.splice(at + by, 0, ...items.splice(at, 1)));
	}
	discard(): void {
		this.#edited = undefined;
	}

	#edit(change: (items: (Item & { key: number })[]) => void): void {
		this.#edited ??= $state.snapshot(this.items) as (Item & { key: number })[];
		change(this.#edited);
	}
}

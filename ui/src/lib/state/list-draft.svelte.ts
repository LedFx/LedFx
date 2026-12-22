/** Whether two lists of flat items say the same. */
export function isSameList(one: readonly object[], other: readonly object[]): boolean {
	// The key is the draft's own, not the item's.
	const text = (item: object) =>
		JSON.stringify(
			Object.entries(item)
				.filter(([name]) => name !== 'key')
				.sort()
		);
	return one.length === other.length && one.every((item, at) => text(item) === text(other[at]!));
}

/**
 * A list that is edited in place and saved as a whole. Until something changes it shows what is stored.
 * The key stays with an item when it moves, so that the focus does too.
 */
export class ListDraft<Item extends object> {
	#stored: () => Item[];
	#edited = $state<(Item & { key: number })[]>();
	/** What was stored when the first change was made. */
	#base = $state.raw<Item[]>([]);

	constructor(stored: () => Item[]) {
		this.#stored = stored;
	}

	items = $derived.by(() => this.#edited ?? this.#stored().map((item, key) => ({ ...item, key })));
	isChanged = $derived.by(() => this.#edited !== undefined);
	/** LedFx got something else meanwhile, which saving would replace. */
	isStale = $derived.by(() => {
		if (!this.#edited) return false;
		const stored = this.#stored();
		if (isSameList(stored, this.#base)) return false;
		// One's own change on its way is what LedFx has, too.
		return !isSameList(stored, this.#edited);
	});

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
		if (!this.#edited) {
			this.#base = this.#stored().map((item) => ({ ...item }));
			this.#edited = $state.snapshot(this.items) as (Item & { key: number })[];
		}
		change(this.#edited);
	}
}

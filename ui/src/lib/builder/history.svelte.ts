/** How many steps back are kept. */
export const LIMIT = 200;

/** The value on the other side of a change, and what the change was. */
interface Step<Value> {
	readonly value: Value;
	readonly what: string;
}

/** Undo and redo over whole values, which are never changed in place. */
export class History<Value> {
	#value = $state.raw() as Value;
	#past = $state.raw<readonly Step<Value>[]>([]);
	#future = $state.raw<readonly Step<Value>[]>([]);
	/** The group that the next change can join. */
	#group?: string;

	constructor(value: Value) {
		this.#value = value;
	}

	get value(): Value {
		return this.#value;
	}
	get canUndo(): boolean {
		return this.#past.length > 0;
	}
	get canRedo(): boolean {
		return this.#future.length > 0;
	}
	get undoes(): string | undefined {
		return this.#past.at(-1)?.what;
	}
	get redoes(): string | undefined {
		return this.#future.at(-1)?.what;
	}

	/**
	 * what: the change in words, such as "width of Waves". Changes of the same group that follow each
	 * other are one step, such as those of a slider while it is dragged.
	 */
	change(next: Value, { what, group }: { what: string; group?: string }): void {
		if (Object.is(next, this.#value)) return;
		if (group === undefined || group !== this.#group) {
			this.#past = [...this.#past, { value: this.#value, what }].slice(-LIMIT);
		}
		this.#future = [];
		this.#value = next;
		this.#group = group;
	}

	/** Ends the group, such as when a slider is let go. */
	settle(): void {
		this.#group = undefined;
	}

	undo(): void {
		const step = this.#past.at(-1);
		if (!step) return;
		this.#past = this.#past.slice(0, -1);
		this.#future = [...this.#future, { value: this.#value, what: step.what }];
		this.#value = step.value;
		this.settle();
	}

	redo(): void {
		const step = this.#future.at(-1);
		if (!step) return;
		this.#future = this.#future.slice(0, -1);
		this.#past = [...this.#past, { value: this.#value, what: step.what }];
		this.#value = step.value;
		this.settle();
	}
}

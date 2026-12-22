/** One thing a reference can point to: shown by name, sent by id. */
export interface Option {
	value: unknown;
	label: string;
	/** What it means, below its name in the list. */
	help?: string;
}

/** The choices for each `x-ledfx-enum-source`. A source without an entry is edited as text. */
export type Sources = Partial<Record<string, Option[]>>;

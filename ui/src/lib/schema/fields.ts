// Turns LedFx's JSON Schemas into fields that a form can show. See docs/design.md, section 5.
//
// This is the only place that knows about JSON Schema. Nothing here, or in the form, may test for a
// certain effect or device: what one needs has to be in its schema.

interface FieldBase {
	key: string;
	label: string;
	help?: string;
	default: unknown;
	required: boolean;
	/** Also required while each of these other settings has one of its values. */
	requiredWhen?: Record<string, unknown[]>;
	readOnly: boolean;
	/** May be null: "not set". */
	nullable: boolean;
	advanced: boolean;
	/** Changes only take effect after LedFx restarts. */
	restart: boolean;
	/** The others only matter while this one is on, so it comes first. */
	leads: boolean;
	/** People see and type it as a percentage of this. The value itself is not in percent. */
	percentOf?: number;
	/** What it may change with while it runs. Whoever can make it change offers that. */
	varies?: 'time' | 'pixel';
}

export type Field = FieldBase &
	(
		| { kind: 'toggle' }
		| { kind: 'slider'; min: number; max: number; step: number }
		| { kind: 'number'; min?: number; max?: number; integer: boolean }
		| {
				kind: 'choice';
				options: (string | number)[];
				labels: Record<string, string>;
				/** What some of the options mean. */
				optionHelp: Record<string, string>;
				/** LedFx may have another value, and takes it. */
				takesOthers?: boolean;
		  }
		| { kind: 'reference'; source: string }
		/** Several of a source, at most max. types: only those of these types fit. */
		| { kind: 'references'; source: string; types: string[]; max?: number }
		/** One of several things to do or to be, each with settings of its own. The value is an object. */
		| {
				kind: 'variant';
				/** The key that says which one it is. */
				by: string;
				options: string[];
				labels: Record<string, string>;
				optionHelp: Record<string, string>;
				parts: Record<string, Field[]>;
		  }
		| { kind: 'color' }
		| { kind: 'gradient' }
		/** One that LedFx has, or a web address. */
		| { kind: 'picture' }
		/** Any text. suggestions: known to work. example: only shows what one looks like. */
		| { kind: 'text'; suggestions: string[]; example?: string }
		/** Several whole numbers, as text with commas. */
		| { kind: 'numbers' }
		/** LedFx never says what it is, only that there is one. */
		| { kind: 'secret' }
		| { kind: 'unsupported' }
	);
export type FieldKind = Field['kind'];
type Shape = Field extends infer Each
	? Each extends Field
		? Omit<Each, keyof FieldBase>
		: never
	: never;

export interface FieldOptions {
	advanced?: string[];
	hidden?: string[];
	/** Settings that need a restart of LedFx. */
	restart?: string[];
}

type Json = Record<string, unknown>;

/** With more whole numbers than this between its limits, a slider can't hit the one you want. */
const MOST_SLIDER_STEPS = 500;
const WIDEST_SLIDER_RANGE = 1000;

export function parseFields(
	schema: unknown,
	{ advanced = [], hidden = [], restart = [] }: FieldOptions = {}
): Field[] {
	const root = asObject(schema);
	const required = asList(root.required);
	const conditions = conditionsIn(root);
	return Object.entries(asObject(root.properties))
		.filter(([key]) => !hidden.includes(key))
		.map(([key, raw]) => {
			const own = asObject(raw);
			const { property, nullable } = unwrapNull(root, resolve(root, own));
			const shape: Shape =
				own.writeOnly === true
					? { kind: 'secret' }
					: own['x-ledfx-picture'] === true
						? { kind: 'picture' }
						: (variantIn(root, own) ?? shapeOf(property, own['x-ledfx-enum-source']));
			return {
				key,
				label: asText(own.title) ?? asText(property.title) ?? key,
				help: asText(own.description),
				default:
					shape.kind === 'secret' ? undefined : (own.default ?? (nullable ? null : undefined)),
				required: required.includes(key),
				requiredWhen: conditions[key],
				readOnly: own.readOnly === true,
				nullable,
				advanced: advanced.includes(key),
				restart: restart.includes(key),
				leads: own['x-ledfx-leads'] === true,
				percentOf: asNumber(own['x-ledfx-percent-of']),
				varies: variesWith(own['x-ledfx-varies']),
				...shape
			} as Field;
		});
}

/** What "if" and "then" make required, by setting. */
function conditionsIn(root: Json): Record<string, Field['requiredWhen']> {
	const rules = [root, ...asList(root.allOf).map(asObject)];
	return Object.fromEntries(
		rules.flatMap((rule) => {
			const when = Object.entries(asObject(asObject(rule.if).properties)).map(([key, raw]) => {
				const property = asObject(raw);
				return [key, 'const' in property ? [property.const] : asList(property.enum)];
			});
			return asList(asObject(rule.then).required).map((key) => [key, Object.fromEntries(when)]);
		})
	);
}

/** The fields as they are with these values: one that is needed now is marked, and not under Advanced. */
export function withNeeds(fields: Field[], values: Readonly<Record<string, unknown>>): Field[] {
	const valueOf = (key: string) =>
		values[key] ?? fields.find((field) => field.key === key)?.default;
	return fields.map((field) => {
		const when = field.requiredWhen && Object.entries(field.requiredWhen);
		return when?.every(([key, wanted]) => wanted.includes(valueOf(key)))
			? { ...field, required: true, advanced: false }
			: field;
	});
}

/** A choice between objects, which a "discriminator" tells apart. */
function variantIn(root: Json, property: Json): Shape | undefined {
	const { propertyName, mapping } = asObject(property.discriminator);
	const by = asText(propertyName);
	if (by === undefined) return undefined;
	const parts = Object.entries(asObject(mapping)).map(([name, $ref]) => {
		const part = resolve(root, { $ref });
		return [name, parseFields({ ...part, $defs: root.$defs }, { hidden: [by] })] as const;
	});
	return {
		kind: 'variant',
		by,
		options: parts.map(([name]) => name),
		...wordsOf(property),
		parts: Object.fromEntries(parts)
	};
}

/** What LedFx calls the options, and what some of them mean. */
const wordsOf = (property: Json) => ({
	labels: asObject(property['x-ledfx-labels']) as Record<string, string>,
	optionHelp: asObject(property['x-ledfx-choice-help']) as Record<string, string>
});

const variesWith = (value: unknown) => (value === 'time' || value === 'pixel' ? value : undefined);

const isDrawn = (format: unknown): format is 'color' | 'gradient' =>
	['color', 'gradient'].includes(format as string);

function shapeOf(property: Json, ownSource: unknown): Shape {
	const source = ownSource ?? property['x-ledfx-enum-source'];
	if (typeof source === 'string') return { kind: 'reference', source };
	if (Array.isArray(property.enum)) {
		return {
			kind: 'choice',
			options: property.enum,
			...wordsOf(property)
		};
	}
	switch (property.type) {
		case 'boolean':
			return { kind: 'toggle' };
		case 'integer':
		case 'number':
			return numberShape(property);
		case 'string':
			if (isDrawn(property.format)) {
				return { kind: property.format };
			}
			if (property['x-ledfx-labels']) {
				const options = asList(property.examples).map(String);
				return { kind: 'choice', options, takesOthers: true, ...wordsOf(property) };
			}
			return textShape(asList(property.examples).map(String));
		case 'array':
			return listShape(asObject(property.items), asNumber(property.maxItems));
		default:
			return { kind: 'unsupported' };
	}
}

function listShape(item: Json, max?: number): Shape {
	const source = asText(item['x-ledfx-enum-source']);
	if (source) {
		const types = asList(item['x-ledfx-enum-types']).map(String);
		return { kind: 'references', source, types, max };
	}
	return item.type === 'integer' ? { kind: 'numbers' } : { kind: 'unsupported' };
}

const textShape = (examples: string[]): Shape =>
	examples.length === 1
		? { kind: 'text', suggestions: [], example: examples[0] }
		: { kind: 'text', suggestions: examples };

function numberShape(property: Json): Shape {
	const { type, minimum, maximum } = property;
	// LedFx takes other numbers too, and makes one of these of them.
	const suggested = asList(property.examples).filter((each) => typeof each === 'number');
	if (suggested.length > 1) {
		return { kind: 'choice', options: suggested, ...wordsOf(property) };
	}
	const integer = type === 'integer';
	const min = asNumber(minimum);
	const max = asNumber(maximum);
	if (min !== undefined && max !== undefined && max > min) {
		const range = max - min;
		if (range <= (integer ? MOST_SLIDER_STEPS : WIDEST_SLIDER_RANGE)) {
			return { kind: 'slider', min, max, step: integer ? 1 : stepFor(range) };
		}
	}
	return { kind: 'number', min, max, integer };
}

/** A hundredth of the range, rounded to a power of ten: 0.01 for 0 to 1, and 0.1 for 0 to 10. */
function stepFor(range: number): number {
	return 10 ** (Math.round(Math.log10(range)) - 2);
}

/** The number of decimals that a step needs. */
export function decimalsOf(step: number): number {
	return Math.max(0, -Math.floor(Math.log10(step)));
}

function resolve(root: Json, property: Json): Json {
	const name = asText(property.$ref)?.match(/^#\/\$defs\/(.+)$/)?.[1];
	return name ? asObject(asObject(root.$defs)[name]) : property;
}

/** "X or null" as X. A real choice of types stays as it is, and is unsupported. */
function unwrapNull(root: Json, property: Json): { property: Json; nullable: boolean } {
	const branches = asList(property.anyOf).map(asObject);
	const others = branches.filter((branch) => branch.type !== 'null');
	if (branches.length === 2 && others.length === 1) {
		return { property: resolve(root, others[0]!), nullable: true };
	}
	return { property, nullable: false };
}

function asObject(value: unknown): Json {
	return typeof value === 'object' && value !== null && !Array.isArray(value)
		? (value as Json)
		: {};
}
function asList(value: unknown): unknown[] {
	return Array.isArray(value) ? value : [];
}
function asText(value: unknown): string | undefined {
	return typeof value === 'string' && value !== '' ? value : undefined;
}
function asNumber(value: unknown): number | undefined {
	return typeof value === 'number' ? value : undefined;
}

/**
 * The document that describes a look to LedFx: a list of nodes that name their inputs (the engine's
 * design, effect-builder-engine-2026-12-22). Nothing outside this file knows its shape.
 *
 * A layer is a node of its generator, one of its mask when it has one, and a "layer" node that puts
 * it on what is below. LedFx keeps the document as it was sent, and a node's state by its id.
 */
import {
	EFFECT,
	same,
	isFollow,
	type Dial,
	type Layer,
	type Look,
	type Param,
	type Params,
	type Plain,
	type ShownEffect
} from './look';

export type WireParam =
	| Plain
	| { follow: string; from: number; to: number; rise_ms?: number; fall_ms?: number; value?: Plain }
	| { formula: string; value?: Plain };

export interface Node {
	id: string;
	type: string;
	name?: string;
	inputs?: Record<string, string>;
	params?: Record<string, WireParam | ShownEffect>;
}

export interface WireDial {
	id: string;
	node: string;
	param: string;
	setting?: string;
	part?: 'from' | 'to';
	label?: string;
}

export interface Definition {
	version: 1;
	nodes: Node[];
	/** The top layer. null when there is none. */
	output?: string | null;
	dials?: WireDial[];
}

/** What a document holds that the look has no place for. */
interface Kept {
	/** The ids in their order. */
	order: string[];
	/** Nodes that nothing shown uses. */
	unused: Node[];
	/** Parts that were given though they are empty, such as "id.params". */
	empty: string[];
	noOutput: boolean;
}

/** A part of a node or document that is written when it holds something, or was there when read. */
function part<Value extends object>(name: string, value: Value, at: string, empty?: Set<string>) {
	const filled = Object.keys(value).length > 0;
	return filled || empty?.has(at) ? { [name]: value } : {};
}

/** Only what is given. */
const given = <Item extends object>(item: Item) =>
	Object.fromEntries(Object.entries(item).filter(([, value]) => value !== undefined)) as {
		[Key in keyof Item]: Exclude<Item[Key], undefined>;
	};

function writeParam(param: Param): WireParam {
	if (typeof param !== 'object' || param === null || !isFollow(param)) return param;
	const { follow, from, to, riseMs, fallMs, value } = param;
	return given({ follow, from, to, rise_ms: riseMs, fall_ms: fallMs, value });
}

const writeParams = ({ params, effect }: { params: Params; effect?: ShownEffect }) => ({
	...Object.fromEntries(Object.entries(params).map(([name, param]) => [name, writeParam(param)])),
	...given({ effect })
});

export function toDefinition({ layers, dials, kept }: Look): Definition {
	const { order, unused, empty, noOutput } = (kept ?? {}) as Partial<Kept>;
	const emptied = new Set(empty);
	const node = (
		id: string,
		type: string,
		name: string | undefined,
		inputs: Record<string, string>,
		params: NonNullable<Node['params']>
	): Node => ({
		id,
		type,
		...given({ name }),
		...part('inputs', inputs, `${id}.inputs`, emptied),
		...part('params', params, `${id}.params`, emptied)
	});

	const nodes: Node[] = [];
	let below: string | undefined;
	for (const layer of layers.toReversed()) {
		const { key, type, name, mask, mode, opacity, invertMask, maskCutoff, hidden } = layer;
		nodes.push(node(key, type, name, {}, writeParams(layer)));
		if (mask) nodes.push(node(mask.key, mask.type, mask.name, {}, writeParams(mask)));
		const inputs = given({ below, image: key, mask: mask?.key });
		const mix = given({
			mode,
			opacity: opacity === undefined ? undefined : writeParam(opacity),
			invert_mask: invertMask,
			mask_cutoff: maskCutoff,
			hidden
		});
		nodes.push(node(layer.node, 'layer', layer.nodeName, inputs, mix));
		below = layer.node;
	}

	// A spare node may have named one that has been removed since. LedFx takes no layer without its
	// picture, so that one goes too.
	const spares = new Map(unused?.map((spare) => [spare.id, spare]));
	const isThere = (id: string) => spares.has(id) || nodes.some((node) => node.id === id);
	for (let before = -1; before !== spares.size;) {
		before = spares.size;
		for (const { id, inputs } of spares.values()) {
			if (inputs?.image !== undefined && !isThere(inputs.image)) spares.delete(id);
		}
	}
	const ids = new Set([...nodes.map(({ id }) => id), ...spares.keys()]);
	for (const spare of spares.values()) {
		if (!spare.inputs) nodes.push(spare);
		else {
			const inputs = Object.entries(spare.inputs).filter(([, id]) => ids.has(id));
			nodes.push({ ...spare, inputs: Object.fromEntries(inputs) });
		}
	}
	// What was read stays in its order; what is new comes after it.
	const places = new Map(order?.map((id, index) => [id, index]));
	const place = ({ id }: Node) => places.get(id) ?? places.size;
	nodes.sort((a, b) => place(a) - place(b));

	const output = below ?? null;
	return {
		version: 1,
		nodes,
		...(!(noOutput && output === null) && { output }),
		...part(
			'dials',
			dials
				.filter(({ node }) => !unused?.some(({ id }) => id === node && !ids.has(id)))
				.map(({ end, ...dial }) => given({ ...dial, part: end })),
			'dials',
			emptied
		)
	};
}

function must(holds: boolean): asserts holds {
	if (!holds) throw new Error('not a stack of layers');
}

function readPlain(value: unknown): Plain {
	if (Array.isArray(value)) return value.map(readPlain);
	must(value === null || ['string', 'number', 'boolean'].includes(typeof value));
	return value as Plain;
}

const optional = <Value>(value: unknown, type: 'string' | 'number' | 'boolean') => {
	must(value === undefined || typeof value === type);
	return value as Value | undefined;
};

function readParam(param: unknown): Param {
	if (typeof param !== 'object' || param === null || Array.isArray(param)) return readPlain(param);
	const { follow, from, to, rise_ms, fall_ms, formula, value } = param as Record<string, unknown>;
	const before = value === undefined ? undefined : readPlain(value);
	if (typeof formula === 'string') return given({ formula, value: before });
	must(typeof follow === 'string' && typeof from === 'number' && typeof to === 'number');
	const riseMs = optional<number>(rise_ms, 'number');
	const fallMs = optional<number>(fall_ms, 'number');
	return given({ follow, from, to, riseMs, fallMs, value: before });
}

/** The settings of a generator, and the effect that it shows if it is one that does. */
function readParams({ type, params = {} }: Node): { params: Params; effect?: ShownEffect } {
	const { effect, ...rest } = params as { effect?: ShownEffect | null };
	const shows = type === EFFECT && !!effect;
	if (shows) must(typeof effect.type === 'string' && typeof (effect.config ?? {}) === 'object');
	const plain = Object.entries(shows ? rest : params);
	return {
		params: Object.fromEntries(plain.map(([name, value]) => [name, readParam(value)])),
		...(shows && { effect })
	};
}

function readOpacity(value: unknown): Layer['opacity'] {
	if (value === undefined) return undefined;
	const param = readParam(value);
	must(typeof param === 'number' || (typeof param === 'object' && !!param && !('length' in param)));
	return param as Layer['opacity'];
}

/** Follows "below" down from the output. */
function read({ nodes, output, dials }: Definition, name: string): Look {
	const left = new Map(nodes.map((node) => [node.id, node]));
	must(left.size === nodes.length);
	/** Each node is used once: nothing feeds two, and nothing loops. */
	const take = (id: unknown, layer: boolean): Node => {
		const node = left.get(id as string);
		must(!!node && typeof node.type === 'string' && (node.type === 'layer') === layer);
		// A generator takes nothing in.
		must(layer || Object.keys(node.inputs ?? {}).length === 0);
		optional(node.name, 'string');
		left.delete(node.id);
		return node;
	};

	const layers: Layer[] = [];
	for (let next: unknown = output ?? undefined; next !== undefined;) {
		const mix = take(next, true);
		const { below, image, mask } = mix.inputs ?? {};
		const generator = take(image, false);
		const masking = mask === undefined ? undefined : take(mask, false);
		const { mode, opacity, invert_mask, mask_cutoff, hidden } = (mix.params ?? {}) as Record<
			string,
			unknown
		>;
		layers.push(
			given({
				key: generator.id,
				node: mix.id,
				type: generator.type,
				...readParams(generator),
				name: generator.name,
				nodeName: mix.name,
				mode: optional<string>(mode, 'string'),
				opacity: readOpacity(opacity),
				invertMask: optional<boolean>(invert_mask, 'boolean'),
				maskCutoff: optional<number>(mask_cutoff, 'number'),
				hidden: optional<boolean>(hidden, 'boolean'),
				mask:
					masking &&
					given({
						key: masking.id,
						type: masking.type,
						...readParams(masking),
						name: masking.name
					})
			})
		);
		next = below;
	}

	const hollow = (value: object | undefined) => !!value && Object.keys(value).length === 0;
	const kept: Kept = {
		order: nodes.map(({ id }) => id),
		unused: [...left.values()],
		empty: [
			...nodes.flatMap(({ id, inputs, params }) => [
				...(hollow(inputs) ? [`${id}.inputs`] : []),
				...(hollow(params) ? [`${id}.params`] : [])
			]),
			...(hollow(dials) ? ['dials'] : [])
		],
		noOutput: output === undefined
	};
	const readDial = ({ id, node, param, setting, part: end, label }: WireDial): Dial =>
		given({ id, node, param, setting, end, label });
	return { name, layers, dials: (dials ?? []).map(readDial), kept };
}

/**
 * The look of a document, or undefined when it can't be shown as a stack. A look is only given when
 * writing it gives the very same document, so that nothing is lost by opening and saving. The name is
 * no part of the document: it is the saved effect's.
 */
export function fromDefinition(document: unknown, name = ''): Look | undefined {
	try {
		if ((document as Definition).version !== 1) return undefined;
		const look = read(document as Definition, name);
		return same(toDefinition(look), document) ? look : undefined;
	} catch {
		// Whatever is missing or of the wrong kind ends up here.
		return undefined;
	}
}

/** Where in the look a reason belongs. No name: the reason is about the part as a whole. */
export interface Refusal {
	key: string;
	part: 'params' | 'mask' | 'layer';
	name?: string;
	/** The setting of the effect that the part shows. */
	setting?: string;
	/** Which part of a follow or formula. */
	field?: 'follow' | 'from' | 'to' | 'riseMs' | 'fallMs' | 'formula' | 'value';
	/** The character of a formula, from 0. */
	position?: number;
}

export interface Reason {
	message: string;
	/** Missing when it belongs to no layer. */
	place?: Refusal;
	/** The id of the dial that was refused. */
	dial?: string;
	/** Nothing is wrong with the look: sent again, LedFx may take it. */
	canPass?: boolean;
}

const FIELDS: Record<string, Refusal['field']> = {
	follow: 'follow',
	from: 'from',
	to: 'to',
	rise_ms: 'riseMs',
	fall_ms: 'fallMs',
	formula: 'formula',
	value: 'value'
};

/** The settings of a layer node that the look calls otherwise. */
const NAMES: Record<string, string> = { invert_mask: 'invertMask' };

/**
 * The reasons of a 422, each at its layer or dial. sent is the document that was refused: its errors
 * point into its lists, and the look may have changed since.
 */
export function errorsOf(
	errors: readonly { loc: readonly (string | number)[]; msg: string }[],
	sent: Definition
): Reason[] {
	const byId = new Map(sent.nodes.map((node) => [node.id, node]));
	const owners = new Map<string, Pick<Refusal, 'key' | 'part'>>();
	for (let id = sent.output; id && !owners.has(id);) {
		const { below, image: key, mask } = byId.get(id)?.inputs ?? {};
		if (key === undefined) break;
		owners.set(key, { key, part: 'params' });
		if (mask !== undefined) owners.set(mask, { key, part: 'mask' });
		owners.set(id, { key, part: 'layer' });
		id = below;
	}

	return errors.map(({ loc, msg: message }) => {
		const [list, index, inside, name, field, position] = loc.slice(loc.indexOf('definition') + 1);
		if (typeof index !== 'number') return { message };
		if (list === 'dials') {
			const dial = sent.dials?.[index]?.id;
			return dial === undefined ? { message } : { message, dial };
		}
		const owner = list === 'nodes' && owners.get(sent.nodes[index]?.id ?? '');
		if (!owner) return { message };
		if (inside !== 'params' || typeof name !== 'string') return { message, place: owner };
		return {
			message,
			place: given({
				...owner,
				name: (owner.part === 'layer' && NAMES[name]) || name,
				setting:
					name === EFFECT && field === 'config' && typeof position === 'string'
						? position
						: undefined,
				field: typeof field === 'string' ? FIELDS[field] : undefined,
				position: typeof position === 'number' && field === 'formula' ? position : undefined
			})
		};
	});
}

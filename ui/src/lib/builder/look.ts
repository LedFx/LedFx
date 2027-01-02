/** A value that stays as it is. Never an object, so that it can't be taken for a follow or a formula. */
export type Plain = string | number | boolean | null | readonly Plain[];

export interface Follow {
	readonly follow: string;
	readonly from: number;
	readonly to: number;
	/** Left out: what suits the signal. */
	readonly riseMs?: number;
	readonly fallMs?: number;
	/** The still value from before, to go back to. */
	readonly value?: Plain;
}

export interface Formula {
	readonly formula: string;
	readonly value?: Plain;
}

export type Param = Plain | Follow | Formula;
export type Params = Readonly<Record<string, Param>>;

/** The type of a layer or mask that shows one of LedFx's effects. */
export const EFFECT = 'effect';

/** Which one, and its settings. What is left out is at its default. */
export interface ShownEffect {
	readonly type: string;
	readonly config?: Readonly<Record<string, unknown>>;
}

export interface Mask {
	readonly key: string;
	readonly type: string;
	readonly params: Params;
	/** Of the type EFFECT, once one is chosen. */
	readonly effect?: ShownEffect;
	readonly name?: string;
}

/**
 * A generator, how it mixes with what is below, and perhaps a mask. What is left out is LedFx's to
 * decide: see LAYER_DEFAULTS.
 */
export interface Layer {
	/** Stays with the layer through every change. Never shown. */
	readonly key: string;
	/** The second lasting id of a layer: the engine keeps the mixing apart from the generator. */
	readonly node: string;
	readonly type: string;
	readonly params: Params;
	/** Of the type EFFECT, once one is chosen. */
	readonly effect?: ShownEffect;
	readonly name?: string;
	readonly nodeName?: string;
	readonly mode?: string;
	/** 0 to 1. */
	readonly opacity?: number | Follow | Formula;
	readonly invertMask?: boolean;
	/** Above 0, to 1. Below 1 a spot of the mask is either on or off. */
	readonly maskCutoff?: number;
	readonly hidden?: boolean;
	readonly mask?: Mask;
}

export const LAYER_DEFAULTS = {
	mode: 'normal',
	opacity: 1,
	invertMask: false,
	maskCutoff: 1,
	hidden: false
} as const;

/** Opens one setting, or one end of a follow, to whoever uses the saved effect. */
export interface Dial {
	readonly id: string;
	/** The key or node of a layer, or the key of a mask. */
	readonly node: string;
	readonly param: string;
	/** Of the effect that the node shows, where param is EFFECT. */
	readonly setting?: string;
	readonly end?: 'from' | 'to';
	readonly label?: string;
}

/** What is edited. The layers are listed from the top down. */
export interface Look {
	readonly name: string;
	readonly layers: readonly Layer[];
	/** In the order they are offered in. */
	readonly dials: readonly Dial[];
	/** What wire.ts needs to write a document back as it was read. Nothing else looks into it. */
	readonly kept?: unknown;
}

export const emptyLook = (name: string): Look => ({ name, layers: [], dials: [] });

/**
 * A setting of a layer's generator, of its mask, or of how it mixes with what is below. setting: one of
 * the effect that the part shows, where name is EFFECT.
 */
export type Place = { readonly key: string } & (
	| { readonly part: 'params' | 'mask'; readonly name: string; readonly setting?: string }
	| { readonly part: 'layer'; readonly name: 'opacity'; readonly setting?: undefined }
);

export const isFollow = (param: Param): param is Follow =>
	typeof param === 'object' && param !== null && 'follow' in param;

export const isFormula = (param: Param): param is Formula =>
	typeof param === 'object' && param !== null && 'formula' in param;

/** Equal all the way down. */
export function same(a: unknown, b: unknown): boolean {
	if (Object.is(a, b)) return true;
	if (typeof a !== 'object' || typeof b !== 'object' || a === null || b === null) return false;
	if (Array.isArray(a) !== Array.isArray(b)) return false;
	const keys = Object.keys(a);
	return (
		keys.length === Object.keys(b).length &&
		keys.every((key) => key in b && same(a[key as keyof typeof a], b[key as keyof typeof b]))
	);
}

/** Not crypto.randomUUID(): LedFx is mostly served over plain HTTP, where browsers don't have it. */
const newKey = () =>
	Array.from(crypto.getRandomValues(new Uint32Array(2)), (part) => part.toString(36)).join('');

export function newLayer(type: string, params: Params = {}): Layer {
	return { key: newKey(), node: newKey(), type, params };
}

export function newMask(type: string, params: Params = {}): Mask {
	return { key: newKey(), type, params };
}

const at = (look: Look, key: string) => look.layers.findIndex((layer) => layer.key === key);
const layerOf = (look: Look, key: string): Layer | undefined => look.layers[at(look, key)];

/** by: -1 is up, 1 is down, and no further than the ends. */
function moved<Item>(items: readonly Item[], from: number, by: number): readonly Item[] {
	const to = Math.min(Math.max(from + by, 0), items.length - 1);
	if (from < 0 || to === from) return items;
	return items.toSpliced(from, 1).toSpliced(to, 0, items[from]!);
}

const nodesOf = ({ key, node, mask }: Layer) => [key, node, ...(mask ? [mask.key] : [])];

/** The key of the layer that a node belongs to. */
export const keyOfNode = ({ layers }: Look, node: string): string | undefined =>
	layers.find((layer) => nodesOf(layer).includes(node))?.key;

const effectAt = (layer: Layer, node: string) =>
	node === layer.key ? layer.effect : node === layer.mask?.key ? layer.mask.effect : undefined;

function paramAt(
	layer: Layer,
	node: string,
	{ param, setting }: Pick<Dial, 'param' | 'setting'>
): Param | undefined {
	if (setting) return effectAt(layer, node)?.config?.[setting] as Param | undefined;
	if (node === layer.key) return layer.params[param];
	if (node === layer.mask?.key) return layer.mask.params[param];
	return param === 'opacity' ? layer.opacity : undefined;
}

/** A follow opens at its ends, a formula not at all. */
function fits(value: Param, end: Dial['end']): boolean {
	if (isFormula(value)) return false;
	return isFollow(value) === !!end;
}

/** Without the dials that a change of a layer has left with nothing to open. */
function dialsAfter(dials: Look['dials'], before: Layer, after: Layer | undefined): Look['dials'] {
	const had = nodesOf(before);
	const has = after ? nodesOf(after) : [];
	const left = dials.filter((dial) => {
		const { node, setting, end } = dial;
		if (!had.includes(node)) return true;
		if (!after || !has.includes(node)) return false;
		// Another effect has other settings.
		if (setting) return effectAt(after, node)?.type === effectAt(before, node)?.type;
		const value = paramAt(after, node, dial);
		if (value === paramAt(before, node, dial)) return true;
		return value !== undefined && fits(value, end);
	});
	return left.length === dials.length ? dials : left;
}

/** The same look when the edit gives the same layer back. */
function edit(look: Look, key: string, change: (layer: Layer) => Layer): Look {
	const index = at(look, key);
	const layer = look.layers[index];
	if (!layer) return look;
	const next = change(layer);
	if (next === layer) return look;
	const dials = dialsAfter(look.dials, layer, next);
	return { ...look, layers: look.layers.with(index, next), dials };
}

/** Above the chosen layer, or on top of all. */
export function add(look: Look, layer: Layer, chosen?: string): Look {
	const index = chosen === undefined ? 0 : Math.max(0, at(look, chosen));
	return { ...look, layers: look.layers.toSpliced(index, 0, layer) };
}

export function remove(look: Look, key: string): Look {
	const layer = layerOf(look, key);
	if (!layer) return look;
	const layers = look.layers.filter((other) => other !== layer);
	return { ...look, layers, dials: dialsAfter(look.dials, layer, undefined) };
}

/** The copy takes the place of the original, which moves down one. It has no dials. */
export function duplicate(look: Look, key: string): Look {
	const layer = layerOf(look, key);
	if (!layer) return look;
	const mask = layer.mask && { mask: { ...layer.mask, key: newKey() } };
	return add(look, { ...layer, key: newKey(), node: newKey(), ...mask }, key);
}

/**
 * Brings a removed layer back with its dials, each to its place in `before`, the look it was removed
 * from. What changed since stays.
 */
export function restore(look: Look, before: Look, key: string): Look {
	const layer = layerOf(before, key);
	if (!layer || layerOf(look, key)) return look;
	const layers = put(look.layers, before.layers, layer, (each) => each.key);
	const nodes = nodesOf(layer);
	const dials = before.dials
		.filter(({ node }) => nodes.includes(node))
		.reduce((all, dial) => put(all, before.dials, dial, ({ id }) => id), look.dials);
	return { ...look, layers, dials };
}

/** Puts an item back: before the next of its old followers that is still there, else at the end. */
function put<Item>(
	items: readonly Item[],
	old: readonly Item[],
	item: Item,
	idOf: (item: Item) => string
): readonly Item[] {
	const ids = items.map(idOf);
	const from = old.indexOf(item);
	const next = old.slice(from + 1).find((each) => ids.includes(idOf(each)));
	if (next) return items.toSpliced(ids.indexOf(idOf(next)), 0, item);
	const previous = old.slice(0, from).findLast((each) => ids.includes(idOf(each)));
	return items.toSpliced(previous ? ids.indexOf(idOf(previous)) + 1 : 0, 0, item);
}

/** An empty name leaves the layer with its type's. */
export function renameLayer(look: Look, key: string, name: string): Look {
	const trimmed = name.trim();
	return edit(look, key, (layer) => {
		if ((layer.name ?? '') === trimmed) return layer;
		const next: { -readonly [Key in keyof Layer]: Layer[Key] } = { ...layer, name: trimmed };
		if (!trimmed) delete next.name;
		return next;
	});
}

/** by: -1 is up, 1 is down. */
export function move(look: Look, key: string, by: number): Look {
	const layers = moved(look.layers, at(look, key), by);
	return layers === look.layers ? look : { ...look, layers };
}

function setMix<Key extends keyof typeof LAYER_DEFAULTS>(
	look: Look,
	key: string,
	name: Key,
	value: NonNullable<Layer[Key]>
): Look {
	return edit(look, key, (layer) =>
		same(layer[name] ?? LAYER_DEFAULTS[name], value) ? layer : { ...layer, [name]: value }
	);
}

export const setHidden = (look: Look, key: string, hidden: boolean) =>
	setMix(look, key, 'hidden', hidden);

export const setMode = (look: Look, key: string, mode: string) => setMix(look, key, 'mode', mode);

export const setInvertMask = (look: Look, key: string, invert: boolean) =>
	setMix(look, key, 'invertMask', invert);

export function setMask(look: Look, key: string, mask: Mask | undefined): Look {
	return edit(look, key, (layer) => {
		if (same(layer.mask, mask)) return layer;
		if (mask) return { ...layer, mask };
		const bare: { -readonly [Key in keyof Layer]: Layer[Key] } = { ...layer };
		delete bare.mask;
		return bare;
	});
}

/** Which effect a layer or its mask shows, and how. */
export function setEffect(
	look: Look,
	key: string,
	part: 'params' | 'mask',
	effect: ShownEffect
): Look {
	return edit(look, key, (layer) => {
		const { mask } = layer;
		if (part === 'params') return same(layer.effect, effect) ? layer : { ...layer, effect };
		return !mask || same(mask.effect, effect) ? layer : { ...layer, mask: { ...mask, effect } };
	});
}

/** The setting as it is in the look. undefined: left to LedFx. */
function valueOf(layer: Layer, place: Place): Param | undefined {
	if (place.part === 'layer') return layer.opacity;
	const part = place.part === 'mask' ? layer.mask : layer;
	if (place.setting !== undefined)
		return part?.effect?.config?.[place.setting] as Param | undefined;
	return part?.params[place.name];
}

const effective = (layer: Layer, place: Place) =>
	valueOf(layer, place) ?? (place.part === 'layer' ? LAYER_DEFAULTS.opacity : undefined);

/** value: undefined leaves the setting to LedFx. */
function withParam(layer: Layer, place: Place, value: Param | undefined): Layer {
	const put = <Item extends object>(item: Item, name: string): Item => {
		const next: Record<string, unknown> = { ...item, [name]: value };
		if (value === undefined) delete next[name];
		return next as Item;
	};
	if (place.part === 'layer') return put(layer, 'opacity');
	const { name, setting } = place;
	const within = <Part extends Pick<Layer, 'params' | 'effect'>>(part: Part): Part => {
		if (setting === undefined) return { ...part, params: put(part.params, name) };
		const { effect } = part;
		return effect
			? { ...part, effect: { ...effect, config: put(effect.config ?? {}, setting) } }
			: part;
	};
	if (place.part === 'params') return within(layer);
	const { mask } = layer;
	return mask ? { ...layer, mask: within(mask) } : layer;
}

export function setParam(look: Look, place: Place, value: Param): Look {
	return edit(look, place.key, (layer) =>
		same(effective(layer, place), value) ? layer : withParam(layer, place, value)
	);
}

export function unsetParam(look: Look, place: Place): Look {
	return edit(look, place.key, (layer) =>
		valueOf(layer, place) === undefined ? layer : withParam(layer, place, undefined)
	);
}

/** The still value of a setting, or the one it had before it moved. */
function stillOf(look: Look, place: Place): { value?: Plain } {
	const layer = layerOf(look, place.key);
	const now = layer && effective(layer, place);
	const value = now !== undefined && (isFollow(now) || isFormula(now)) ? now.value : now;
	return value === undefined || value === null ? {} : { value };
}

/**
 * The rise and fall are left to LedFx. from and to are what the setting moves between. A dial of the
 * setting stays, and opens the value at loud.
 */
export function follow(look: Look, place: Place, signal: string, from: number, to: number): Look {
	const dial = dialAt(look, place);
	const next = setParam(look, place, { follow: signal, from, to, ...stillOf(look, place) });
	if (!dial || next === look) return next;
	const dials = look.dials.map((each) => (each === dial ? { ...each, end: 'to' as const } : each));
	return { ...next, dials };
}

export function setFormula(look: Look, place: Place, formula: string): Look {
	return setParam(look, place, { formula, ...stillOf(look, place) });
}

/**
 * Ends a follow or a formula with the value from before. A follow without one (a document that
 * somebody else wrote) goes to the middle of from and to. step: what the setting counts in. The dials
 * of a follow's ends become one of the setting.
 */
export function unfollow(look: Look, place: Place, step?: number): Look {
	const layer = layerOf(look, place.key);
	const now = layer && valueOf(layer, place);
	if (now === undefined || !(isFollow(now) || isFormula(now))) return look;
	let { value } = now;
	if (value === undefined || value === null) {
		if (!isFollow(now)) return look;
		const middle = (now.from + now.to) / 2;
		value = Number((step ? Math.round(middle / step) * step : middle).toPrecision(12));
	}
	const [first, ...others] = [dialAt(look, place, 'from'), dialAt(look, place, 'to')]
		.filter((dial) => dial !== undefined)
		.sort((a, b) => look.dials.indexOf(a) - look.dials.indexOf(b));
	const next = setParam(look, place, value);
	if (!first) return next;
	const dials = look.dials
		.filter((dial) => !others.includes(dial))
		.map((dial) => {
			if (dial !== first) return dial;
			const { id, node, param, label } = dial;
			return { id, node, param, ...(label !== undefined && { label }) };
		});
	return { ...next, dials };
}

function nodeFor(layer: Layer, { part }: Place): string | undefined {
	if (part === 'layer') return layer.node;
	return part === 'mask' ? layer.mask?.key : layer.key;
}

function dialAt(look: Look, place: Place, end?: Dial['end']): Dial | undefined {
	return dialsOf(look, place).find((dial) => (dial.end ?? undefined) === end);
}

/** Those of a setting: none, one, or one for each end of a follow. */
function dialsOf(look: Look, place: Place): readonly Dial[] {
	const layer = layerOf(look, place.key);
	const node = layer && nodeFor(layer, place);
	return look.dials.filter(
		(dial) =>
			dial.node === node &&
			dial.param === place.name &&
			(dial.setting ?? undefined) === place.setting
	);
}

export const hasDial = (look: Look, place: Place) => dialsOf(look, place).length > 0;

/** What a light calls it. undefined: the setting's own name. */
export const labelOfDial = (look: Look, place: Place) => dialsOf(look, place)[0]?.label;

/**
 * Lets every light that runs the effect have a value of its own there. Of a follow it is the one at
 * loud. One that was closed since the look was saved comes back as it was, as lights keep their values by
 * its id.
 */
export function openDial(look: Look, place: Place, saved?: Look): Look {
	const layer = layerOf(look, place.key);
	const node = layer && nodeFor(layer, place);
	if (!node || hasDial(look, place)) return look;
	const { setting } = place;
	const value = paramAt(layer, node, { param: place.name, setting });
	const follows = value !== undefined && isFollow(value);
	const wasIn = saved && layerOf(saved, place.key);
	const isOfAnother =
		!!setting && wasIn && effectAt(wasIn, node)?.type !== effectAt(layer, node)?.type;
	const before = (isOfAnother ? [] : (saved?.dials ?? [])).filter(
		(dial) =>
			dial.node === node && // another mask has another one
			dial.param === place.name &&
			(dial.setting ?? undefined) === setting &&
			!!dial.end === follows &&
			!look.dials.some(({ id }) => id === dial.id)
	);
	if (before.length > 0) return { ...look, dials: [...look.dials, ...before] };
	const dial: Dial = {
		id: `dial_${newKey()}`,
		node,
		param: place.name,
		...(setting !== undefined && { setting }),
		...(follows && { end: 'to' })
	};
	return { ...look, dials: [...look.dials, dial] };
}

/** Gives a dial a name on the lights, unless it has one. */
export function labelDial(look: Look, place: Place, label: string): Look {
	const bare = dialsOf(look, place).filter((dial) => dial.label === undefined);
	if (bare.length === 0) return look;
	return {
		...look,
		dials: look.dials.map((dial) => (bare.includes(dial) ? { ...dial, label } : dial))
	};
}

/** By this id LedFx finds the gradient for the colors of an album, and for a change of all effects at once. */
export const MAIN_GRADIENT = 'gradient';

/**
 * Makes the first of these the main gradient, if there is none. Not one of a mask, as nobody sees its
 * colors. Lights keep their values by the ids of
 * the dials, so one that is saved keeps its id.
 */
export function chooseMainGradient(look: Look, places: readonly Place[], saved?: Look): Look {
	const main = places
		.filter(({ part }) => part !== 'mask')
		.map((place) => dialAt(look, place))
		.find((dial) => dial && !saved?.dials.some(({ id }) => id === dial.id));
	if (!main || look.dials.some(({ id }) => id === MAIN_GRADIENT)) return look;
	return {
		...look,
		dials: look.dials.map((dial) => (dial === main ? { ...dial, id: MAIN_GRADIENT } : dial))
	};
}

export function closeDial(look: Look, place: Place): Look {
	const closed = dialsOf(look, place);
	if (closed.length === 0) return look;
	return { ...look, dials: look.dials.filter((dial) => !closed.includes(dial)) };
}

/** Where a dial's setting is. undefined: the look has no such node. */
export function placeOfDial({ layers }: Look, { node, param, setting }: Dial): Place | undefined {
	const inside = { name: param, ...(setting && { setting }) };
	for (const { key, node: mixing, mask } of layers) {
		if (node === key) return { key, part: 'params', ...inside };
		if (node === mask?.key) return { key, part: 'mask', ...inside };
		// Of the mixing, only the opacity can follow; a dial of another setting of it is a plain one.
		if (node === mixing) return { key, part: 'layer', name: param as 'opacity' };
	}
}

/** Any setting at a still value, also those of the mixing that have no place in a Layer's params. */
export function setPlain(look: Look, place: Place, value: Plain): Look {
	const { key, part } = place;
	const name: string = place.name;
	if (part === 'layer' && name === 'mode') return setMode(look, key, value as string);
	if (part === 'layer' && name === 'hidden') return setHidden(look, key, !!value);
	if (part === 'layer' && name === 'invert_mask') return setInvertMask(look, key, !!value);
	if (part === 'layer' && name === 'mask_cutoff')
		return setMix(look, key, 'maskCutoff', value as number);
	return setParam(look, place, value);
}

/** With these values at its dials, by their ids, such as those that a light has. */
export function withDials(look: Look, values: Readonly<Record<string, unknown>>): Look {
	return look.dials.reduce((now, dial) => {
		const value = values[dial.id] as Plain | undefined;
		const place = placeOfDial(now, dial);
		if (value === undefined || !place) return now;
		if (!dial.end) return setPlain(now, place, value);
		const layer = layerOf(now, place.key);
		const follow = layer && valueOf(layer, place);
		return follow !== undefined && isFollow(follow)
			? setParam(now, place, { ...follow, [dial.end]: value })
			: now;
	}, look);
}

// What a lighting desk does in LedFx: which of its channels do what with which lights.
import { type DmxAction, type DmxValues } from '$lib/dmx';
import type { components } from '../generated/v2';
import { renaming } from '../errors';
import { answer, v2 } from '../http';
import type { IntegrationId, VenueId, VirtualId } from '../types';

export type DmxTarget = { kind: 'light'; id: VirtualId } | { kind: 'venue'; id: VenueId };

type Schemas = components['schemas'];
export type StoredMapping =
	| Schemas['TriggerMapping']
	| Schemas['ColorMapping']
	| Schemas['FixtureMapping']
	| Schemas['UnusableMapping'];

export interface DmxDraft {
	/** Press a pad of a venue, give the effects a colour, or show a colour instead of the effect. */
	does: DmxAction;
	active: boolean;
	/** From 0, as in Art-Net. */
	universe: number;
	/** From 1, in the order of PARTS. */
	channels: number[];
	target?: DmxTarget;
	/** The pad to press, counted from 0. */
	pad?: number;
	/** What it does in LedFx so far, for one that is stored. */
	did?: DmxAction;
}
export type DmxLink = DmxDraft & { id: string };
/** One that LedFx can't use, as an older version stored it. It can only be removed. */
export interface BrokenDmxLink {
	id: string;
	isBroken: true;
	/** Why, in LedFx's words. */
	reasons: string[];
}
export type DmxEntry = DmxLink | BrokenDmxLink;

/** LedFx's names for the channels, in the order of PARTS. */
const CHANNELS = { press: ['button'], color: ['r', 'g', 'b'], wash: ['dimmer', 'r', 'g', 'b'] } as const;
const TYPES = { press: 'trigger', color: 'color', wash: 'fixture' } as const;
const ACTIONS = { trigger: 'press', color: 'color', fixture: 'wash' } as const;

const LIST = '/api/v2/integrations/{integration_id}/mappings';
const ONE = '/api/v2/integrations/{integration_id}/mappings/{mapping_id}';
const at = (integration_id: IntegrationId) => ({ params: { path: { integration_id } } });
const atOne = (integration_id: IntegrationId, mapping_id: string) => ({
	params: { path: { integration_id, mapping_id } }
});

export async function getDmxLinks(id: IntegrationId): Promise<DmxEntry[]> {
	return (await answer(v2.GET(LIST, at(id)))).map(linkOf);
}

export async function getDmxValues(id: IntegrationId): Promise<DmxValues> {
	const { universes } = await answer(v2.GET('/api/v2/integrations/{integration_id}/dmx', at(id)));
	return Object.fromEntries(universes.map(({ universe, values }) => [universe, values]));
}

export function linkOf(mapping: StoredMapping): DmxEntry {
	const { id, type } = mapping;
	if (type === 'unusable') {
		const reasons = [...new Set(mapping.errors.map(({ msg }) => msg))];
		return { id, isBroken: true, reasons };
	}
	const { active, universe, venue_id } = mapping;
	const does = ACTIONS[type];
	const channels: Partial<Record<string, number>> = mapping.channels;
	const virtual_id = type === 'trigger' ? null : mapping.virtual_id;
	return {
		id,
		does,
		did: does,
		active,
		universe,
		channels: CHANNELS[does].map((name) => channels[name]!),
		target: virtual_id
			? { kind: 'light', id: virtual_id as VirtualId }
			: venue_id
				? { kind: 'venue', id: venue_id as VenueId }
				: undefined,
		pad: type === 'trigger' ? (mapping.pad_index ?? undefined) : undefined
	};
}

/** Its settings, without its type. */
export function settingsOf({ does, active, universe, channels, target, pad }: DmxDraft) {
	const idOf = (kind: DmxTarget['kind']) => (target?.kind === kind ? target.id : null);
	return {
		active,
		universe,
		channels: Object.fromEntries(CHANNELS[does].map((name, i) => [name, channels[i]])),
		venue_id: idOf('venue'),
		...(does === 'press' ? { pad_index: pad ?? null } : { virtual_id: idOf('light') })
	};
}

/** Adds a link, or with its id changes it. */
export async function saveDmxLink(
	id: IntegrationId,
	link: DmxDraft & { id?: string }
): Promise<void> {
	const settings = settingsOf(link);
	// Not checked: which settings go with which type is known only as this runs.
	const body = { type: TYPES[link.does], ...settings } as never;
	if (link.id === undefined) await answer(v2.POST(LIST, { ...at(id), body }));
	// It stays what it is, and keeps the settings that this app doesn't show.
	else if (link.did === link.does) {
		// The channels are a list here, and one setting.
		const saved = answer(v2.PATCH(ONE, { ...atOne(id, link.id), body: settings as never }));
		await renaming({ channels: 'channels' }, saved);
	}
	else await answer(v2.PUT(ONE, { ...atOne(id, link.id), body }));
}

export async function setDmxLinkActive(
	id: IntegrationId,
	link: string,
	active: boolean
): Promise<void> {
	await answer(v2.PATCH(ONE, { ...atOne(id, link), body: { active } }));
}

export async function removeDmxLink(id: IntegrationId, link: string): Promise<void> {
	await answer(v2.DELETE(ONE, atOne(id, link)));
}

// The settings schemas, as this app uses them. Their texts and marks are LedFx's.
import { m } from '$lib/paraglide/messages.js';
import type { FieldOptions } from '$lib/schema/fields';
import type { components } from '../generated/v2';
import { ApiError } from '../errors';
import { answer, inPageLanguage, v2 } from '../http';
import type { Settings } from '../types';

/** What parseFields needs to know. */
export interface SettingsSchema extends FieldOptions {
	/** JSON Schema. */
	schema: unknown;
}
interface PluginType extends SettingsSchema {
	id: string;
	name: string;
}
export interface EffectType extends PluginType {
	/** The group that it is in, as people call it. */
	category: string;
	/** What it shows, and what in the music it follows. Not of a saved one. */
	summary: string | null;
	/** What else people may look for when they want it. */
	searchWords: string[];
	/** It is made for a matrix. */
	usesRows: boolean;
	/** The effects that it runs itself, such as the mask of a Blender, in the order to show them. */
	parts: { key: string; label: string; help: string }[];
	/** A layer of an effect that people make can show it. */
	usableAsLayer: boolean;
	/** Another effect can run it as one of those. */
	usableAsPart: boolean;
	/** And no light can. It has no presets. */
	onlyAsPart: boolean;
}
export interface DeviceType extends PluginType {
	/** LedFx can search for them. */
	discoverable: boolean;
	/** LedFx looks for them by itself. */
	findsItself: boolean;
	/** What has to run before LedFx can find it, in its words. */
	hasToBeOn: string | null;
	/** The settings that can be chosen when a device that was found is added. */
	askWhenAdding: string[];
	/** The bridge or server that they are behind. Null for those that LedFx reaches by itself. */
	hubType: HubTypeId | null;
}
export type HubTypeId = components['schemas']['HubSchema']['type'];
export interface HubType extends PluginType {
	id: HubTypeId;
	summary: string;
	/** What to call one in a sentence. */
	word: string;
	/** What to do first. */
	about?: string;
	/** What to do when nothing is behind it. */
	nothingBehind: string;
	/** Not one that LedFx has to be paired with. */
	canAdd: boolean;
	/** The settings that can change later. */
	changeable: string[];
}
export interface IntegrationType extends PluginType {
	summary: string;
	/** Not one that does nothing until another app does its part. */
	canAdd: boolean;
}

export type SoundServerType = components['schemas']['AudioServerSchema']['type'];
export interface SoundServerKind extends PluginType {
	id: SoundServerType;
	summary: string;
	/** The others stay as they were when the server was added. */
	changeable: string[];
}

/** Parts of LedFx's config with settings of their own. */
export type ConfigSection = 'audio' | 'melbanks' | 'silence_scene';
/** Settings that aren't a plugin's: of LedFx, of all lights together, of its sound, of each light. */
export type SettingsKind = 'ledfx' | 'lights' | 'light' | ConfigSection;

export interface Schemas {
	effectTypes: EffectType[];
	deviceTypes: DeviceType[];
	hubTypes: HubType[];
	integrationTypes: IntegrationType[];
	soundServerTypes: SoundServerKind[];
	settings: Record<SettingsKind, SettingsSchema>;
	/** The effect that shows a track, by what LedFx does with it. Null: the effects that run do. */
	nowPlayingEffects: Partial<Record<Answer['NowPlayingSchema']['type'], string | null>>;
}

interface ObjectSchema {
	properties?: Record<string, { $ref?: string }>;
	$defs?: Record<string, ObjectSchema>;
}

/** This app shows none for devices and lights. */
const ICONS = ['icon_name'];

/** What a new one starts with, where LedFx has no default or one of no use. */
export const STARTS: Partial<Record<string, Settings>> = {
	mqtt: { topic: 'ledfx' },
	// Read when it is used, in the language of then.
	dmx_input: {
		get name() {
			return m.dmx_input_default_name();
		}
	}
};
const withStarts = (schema: ObjectSchema, starts: Settings = {}): ObjectSchema => ({
	...schema,
	properties: Object.fromEntries(
		Object.entries(schema.properties ?? {}).map(([key, property]) => [
			key,
			key in starts ? { ...property, default: starts[key] } : property
		])
	)
});

/** Of LedFx's own settings, those that have a page or a place of their own. */
const ELSEWHERE = ['audio', 'melbanks', 'melbank_collection', 'silence_scene', 'global_brightness'];
/** Who may reach LedFx through a browser. A mistake there locks people out, or lets others in. */
const ACCESS = ['allowed_origins', 'allowed_hosts', 'allow_null_origin'];

/** The schema of a setting that has settings of its own. */
function partOf({ properties, $defs }: ObjectSchema, key: string): ObjectSchema {
	const name = properties?.[key]?.$ref?.split('/').at(-1);
	return { ...(name && $defs?.[name]), $defs };
}

type Section = Pick<Answer['ConfigSchema'], 'advanced' | 'restart' | 'changeable'> & {
	schema: ObjectSchema;
};
/** Only these of LedFx's own settings. */
const pick = ({ schema }: Section, keys: string[]): ObjectSchema => ({
	...schema,
	properties: Object.fromEntries(
		Object.entries(schema.properties ?? {}).filter(([key]) => keys.includes(key))
	)
});

type Answer = components['schemas'];
type Schema = Answer[
	| 'EffectSchema'
	| 'EffectPartSchema'
	| 'DeviceSchema'
	| 'IntegrationSchema'
	| 'HubSchema'
	| 'AudioServerSchema'
	| 'ConfigSchema'
	| 'NowPlayingSchema'];
type Kind = Schema['kind'];

const effectTypeOf = ({
	type,
	search_words,
	category_name,
	uses_rows,
	usable_as_part,
	usable_as_layer,
	parts,
	...rest
}: Answer['EffectSchema']): EffectType => ({
	id: type,
	...rest,
	category: category_name,
	searchWords: search_words,
	usesRows: uses_rows,
	parts: parts.map(({ key, title, description }) => ({ key, label: title, help: description })),
	usableAsPart: usable_as_part,
	usableAsLayer: usable_as_layer,
	onlyAsPart: false
});

/** One type of effect. None when there is no such effect (any more). */
export async function getEffectType(type: string) {
	const path = { kind: 'effect' as const, type };
	try {
		const schema = await answer(
			v2.GET('/api/v2/schemas/{kind}/{type}', { params: { path, query: inPageLanguage() } })
		);
		return effectTypeOf(schema as Answer['EffectSchema']);
	} catch (error) {
		if (error instanceof ApiError && error.status === 404) return undefined;
		throw error;
	}
}

export async function getSchemas(): Promise<Schemas> {
	const all: Schema[] = await answer(
		v2.GET('/api/v2/schemas', { params: { query: inPageLanguage() } })
	);
	const of = <K extends Kind>(kind: K) =>
		all.filter((each): each is Extract<Schema, { kind: K }> => each.kind === kind);
	const section = (type: Answer['ConfigSchema']['type']): Section =>
		of('config').find((each) => each.type === type) ?? {
			schema: {},
			advanced: [],
			restart: [],
			changeable: []
		};
	const core = section('core');
	const audio = section('audio');
	const elsewhere = [...ELSEWHERE, ...ACCESS];
	return {
		effectTypes: [
			...of('effect').map(effectTypeOf),
			...of('effect_part').map(({ type, search_words, ...rest }) => ({
				id: type,
				...rest,
				category: m.schemas_from_lights(),
				searchWords: search_words,
				usesRows: false,
				parts: [],
				usableAsPart: true,
				usableAsLayer: false,
				onlyAsPart: true
			}))
		],
		deviceTypes: of('device').map(
			({ type, hidden, ask_when_adding, found_by_itself, has_to_be_on, hub_type, ...rest }) => ({
				id: type,
				...rest,
				hidden: [...hidden, ...ICONS],
				askWhenAdding: ask_when_adding,
				findsItself: found_by_itself,
				hasToBeOn: has_to_be_on,
				hubType: hub_type as HubTypeId | null
			})
		),
		hubTypes: of('hub').map(({ type, can_add, nothing_behind, schema, ...rest }) => ({
			id: type,
			...rest,
			schema,
			about: (schema as { description?: string }).description,
			nothingBehind: nothing_behind,
			canAdd: can_add
		})),
		integrationTypes: of('integration').map(({ type, can_add, schema, ...rest }) => ({
			id: type,
			...rest,
			canAdd: can_add,
			schema: withStarts(schema, STARTS[type])
		})),
		soundServerTypes: of('audio_server').map(({ type, ...rest }) => ({ id: type, ...rest })),
		settings: {
			ledfx: {
				schema: pick(
					core,
					core.changeable.filter((key) => !elsewhere.includes(key))
				),
				advanced: core.advanced,
				restart: core.restart
			},
			lights: { schema: pick(core, ['global_brightness']) },
			audio: {
				schema: audio.schema,
				advanced: audio.advanced,
				// The input has a list of its own.
				hidden: Object.keys(audio.schema.properties ?? {}).filter(
					(key) => key === 'audio_device_id' || !audio.changeable.includes(key)
				)
			},
			melbanks: section('melbanks'),
			silence_scene: { schema: partOf(core.schema, 'silence_scene') },
			light: { ...section('virtuals'), hidden: ICONS }
		},
		nowPlayingEffects: Object.fromEntries(
			of('now_playing').map(({ type, effect_id }) => [type, effect_id])
		)
	};
}

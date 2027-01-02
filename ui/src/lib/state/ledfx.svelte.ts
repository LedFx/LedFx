import { createContext } from 'svelte';
import { api } from '$lib/api/client';
import { messageOf } from '$lib/api/errors';
import {
	Live,
	TOPICS,
	type ConnectionStatus,
	type Heard,
	type SongPart,
	type Topic
} from '$lib/api/live';
import type { Notice } from '$lib/api/notices';
import {
	GAP,
	type Audio,
	type Device,
	type DeviceId,
	type DeviceType,
	type Effect,
	type EffectType,
	type FrameRate,
	type LogLine,
	type Integration,
	type Hub,
	type HubId,
	type HubType,
	type IntegrationId,
	type IntegrationType,
	type SoundServerKind,
	type NowPlaying,
	type Offer,
	type OnNetwork,
	type OscLive,
	type Palette,
	type Place,
	type Player,
	type Playlist,
	type PlaylistId,
	type PresetId,
	type SavedEffect,
	type Scene,
	type SceneId,
	type Segment,
	type Settings,
	type SoundServer,
	type SettingsKind,
	type Schemas,
	type SettingsSchema,
	type System,
	type UpdateReport,
	type Updates,
	type Venue,
	type VenueId,
	type Virtual,
	type VirtualId
} from '$lib/api/types';
import { m } from '$lib/paraglide/messages.js';
import type { DmxValues } from '$lib/dmx';
import type { Available } from '$lib/layout/change';
import type { Sources } from '$lib/components/schema-form/sources';
import { Previews } from '$lib/preview/previews';
import { parseFields, type Field } from '$lib/schema/fields';
import { optionsByName } from '$lib/text';
import { Presets } from './presets.svelte';
import { RecordedProblem } from './problem-recording.svelte';
import { CHANGES, readingAfter } from './changes';
import { connection } from './connection.svelte';
import { Install } from './install.svelte';
import { latest } from './latest';
import { readLights } from './lights';
import { Outage } from './outage.svelte';

/** Until what could not be read is read again. */
const RETRY_MS = 3000;

/**
 * What LedFx has, kept up to date. A notice only says that something changed; the new state is
 * always read over REST, so each value has one source.
 */
export class LedFx {
	/** LedFx's API. A change reads what it changed (./changes) before it resolves. */
	readonly api = readingAfter(api, CHANGES, (changes) =>
		Promise.all(
			changes.map((each) =>
				typeof each === 'string' ? this.refresh(each) : this.refresh('lights', [each])
			)
		)
	);
	readonly install = new Install(this.api);
	readonly problem = new RecordedProblem(this.api);
	status = $state<ConnectionStatus>('connecting');
	virtuals = $state.raw<Virtual[]>([]);
	/** What LedFx is, and how it runs. */
	system = $state.raw<System>();
	devices = $state.raw<Device[]>([]);
	/** The bridges and servers that devices are behind. */
	hubs = $state.raw<Hub[]>([]);
	/** What LedFx found by itself. */
	onNetwork = $state.raw<OnNetwork>({
		state: 'starting',
		reason: null,
		isSearching: false,
		offers: []
	});
	effectTypes = $state.raw<EffectType[]>([]);
	deviceTypes = $state.raw<DeviceType[]>([]);
	hubTypes = $state.raw<HubType[]>([]);
	integrationTypes = $state.raw<IntegrationType[]>([]);
	soundServerTypes = $state.raw<SoundServerKind[]>([]);
	/** The effect that shows a track, by what LedFx does with it. */
	nowPlayingEffects = $state.raw<Schemas['nowPlayingEffects']>({});
	integrations = $state.raw<Integration[]>([]);
	/** The settings that LedFx and every light have. */
	settings = $state.raw<Partial<Record<SettingsKind, SettingsSchema>>>({});
	scenes = $state.raw<Scene[]>([]);
	playlists = $state.raw<Playlist[]>([]);
	venues = $state.raw<Venue[]>([]);
	/** What plays now. */
	player = $state.raw<Player | null>(null);
	audio = $state.raw<Audio>({ inputs: [] });
	/** The track that plays, and what the lights do with it. */
	nowPlaying = $state.raw<NowPlaying>();
	/** The servers it can take sound from. */
	soundServers = $state.raw<SoundServer[]>([]);
	/** LedFx's own settings. There are more in it than a form shows. */
	config = $state.raw<Settings>({});
	palette = $state.raw<Palette>({ colors: [], gradients: [] });
	/** The effects that people built. Each is one of effectTypes too. */
	savedEffects = $state.raw<SavedEffect[]>([]);
	/** What an update of LedFx changed, until someone has seen it. */
	updateReport = $state.raw<UpdateReport | null>(null);
	/** Whether there is a newer LedFx. */
	updates = $state.raw<Updates | null>(null);
	/** Everything has been read at least once. */
	loaded = $state(false);
	/** Why something could not be read the last time, by what it is. */
	#problems = $state<Record<string, string>>({});
	/** Why something that shows may be out of date. */
	error = $derived.by((): string | undefined => Object.values(this.#problems)[0]);
	/** What was never read yet. */
	#missing = [...TOPICS, 'schemas'];

	readonly previews: Previews;
	#live: Live;
	#outage = new Outage();
	#fields = new WeakMap<SettingsSchema, Field[]>();

	constructor() {
		this.#live = new Live({
			onStatus: (status) => {
				this.status = status;
				if (status === 'reconnecting') this.#outage.begins();
				else if (status === 'ready') this.#outage.ends();
			},
			onReady: () => {
				connection.times++;
				this.install.isBack();
				this.#readAll();
			}
		});
		this.previews = new Previews(this.#live);
		for (const topic of TOPICS)
			this.#live.onChanged(topic, (notices) => void this.refresh(topic, notices));
		this.#live.onEffectSchemaChanged((type) => this.#rereadSchemas(type));
	}

	/** All that LedFx lights is dark, whatever runs on it. */
	get lightsOff(): boolean {
		return this.system?.lights_off ?? false;
	}

	/** LedFx sends nothing to the lights. */
	get paused(): boolean {
		return this.system?.sending_paused ?? false;
	}

	connect(): () => void {
		window.addEventListener('beforeunload', this.#outage.leaves);
		this.#live.connect();
		return () => {
			window.removeEventListener('beforeunload', this.#outage.leaves);
			this.#live.close();
		};
	}

	/** What of the lights is out of date: what these notices name, or everything (null). */
	#staleLights: Notice[] | null = null;
	#readers: Record<Topic, () => Promise<void>> = {
		lights: this.#reader('lights', async () => {
			const stale = this.#staleLights;
			this.#staleLights = [];
			try {
				({
					virtuals: this.virtuals,
					devices: this.devices,
					system: this.system
				} = await readLights(this, stale));
			} catch (error) {
				this.#staleLights = null;
				throw error;
			}
		}),
		hubs: this.#reader('hubs', async () => {
			this.hubs = await api.hubs();
		}),
		onNetwork: this.#reader('onNetwork', async () => {
			this.onNetwork = await api.onNetwork();
		}),
		scenes: this.#reader('scenes', async () => {
			this.scenes = await api.scenes();
		}),
		playlists: this.#reader('playlists', async () => {
			[this.playlists, this.player] = await Promise.all([api.playlists(), api.player()]);
		}),
		venues: this.#reader('venues', async () => {
			this.venues = await api.venues();
		}),
		integrations: this.#reader('integrations', async () => {
			this.integrations = await api.integrations();
		}),
		palette: this.#reader('palette', async () => {
			this.palette = await api.palette();
		}),
		effects: this.#reader('effects', async () => {
			this.savedEffects = await api.savedEffects();
		}),
		audio: this.#reader('audio', async () => {
			[this.audio, this.soundServers] = await Promise.all([api.audio(), api.soundServers()]);
		}),
		nowPlaying: this.#reader('nowPlaying', async () => {
			this.nowPlaying = await api.nowPlaying();
		}),
		config: this.#reader('config', async () => {
			this.config = await api.config();
		}),
		report: this.#reader(
			'report',
			async () => {
				this.updateReport = await api.updateReport();
			},
			false
		),
		problem: this.#reader(
			'problem',
			async () => {
				this.problem.isRead(await api.recording());
			},
			false
		),
		updates: this.#reader(
			'updates',
			async () => {
				this.updates = await api.updates();
				const job = this.updates.install_job_id;
				if (job) void this.install.follow(job);
			},
			false
		)
	};
	/** What of the schemas is out of date: these types of effect, or everything (null). */
	// eslint-disable-next-line svelte/prefer-svelte-reactivity -- nothing shows it
	#stale = new Set<string | null>();
	// One reader for all of it, so that an older answer never takes the place of a newer one.
	#readSchemas = this.#reader('schemas', async () => {
		const stale = [...this.#stale];
		this.#stale.clear();
		try {
			if (stale.includes(null)) await this.#readAllSchemas();
			else for (const type of stale) await this.#readEffectType(type!);
		} catch (error) {
			for (const type of stale) this.#stale.add(type);
			throw error;
		}
		// Made here, outside any $derived, so that a page can look them up in one.
		for (const { id, onlyAsPart } of this.effectTypes) if (!onlyAsPart) this.presetsOf(id);
	});

	async #readAllSchemas(): Promise<void> {
		({
			effectTypes: this.effectTypes,
			deviceTypes: this.deviceTypes,
			hubTypes: this.hubTypes,
			integrationTypes: this.integrationTypes,
			soundServerTypes: this.soundServerTypes,
			settings: this.settings,
			nowPlayingEffects: this.nowPlayingEffects
		} = await api.schemas());
	}

	async #readEffectType(type: string): Promise<void> {
		const read = await api.effectType(type);
		const others = this.effectTypes.filter(({ id }) => id !== type);
		this.effectTypes = read ? [...others, read] : others;
	}

	#rereadSchemas(type: string | null): void {
		this.#stale.add(type);
		void this.#readSchemas();
	}

	/**
	 * Reads a topic again. After a change of our own: LedFx's notice about it may come later. Of the
	 * lights only what the notices name, if there are any.
	 */
	refresh(topic: Topic, notices?: Notice[]): Promise<void> {
		if (topic === 'lights')
			this.#staleLights = notices && this.#staleLights ? [...this.#staleLights, ...notices] : null;
		return this.#readers[topic]();
	}

	// A cache, filled while a page is drawn: reactive, it would be a change of state during that.
	// eslint-disable-next-line svelte/prefer-svelte-reactivity
	#presets = new Map<string, Presets>();
	/**
	 * The presets of a type of effect, kept as LedFx has them while something shows them. Those of
	 * every type are made with the schemas: one made in a $derived would belong to that $derived.
	 */
	presetsOf(type: string): Presets {
		let presets = this.#presets.get(type);
		if (!presets) {
			presets = new Presets(type, (of, listener) => this.onPresetsChanged(of, listener));
			this.#presets.set(type, presets);
		}
		return presets;
	}

	/** Calls the listener when a preset of an effect was added, changed or removed. */
	onPresetsChanged(type: string, listener: () => void): () => void {
		return this.#live.onPresetsChanged(type, listener);
	}

	/** Calls the listener when an effect that is being made shows otherwise, or has ended. */
	onDraftChanged(id: string, listener: () => void): () => void {
		return this.#live.onDraftChanged(id, listener);
	}

	/** Calls the listener when a picture was added, replaced or removed. */
	onPicturesChanged(listener: () => void): () => void {
		return this.#live.onPicturesChanged(listener);
	}

	/** Calls the listener when this picture was replaced, removed or added again. */
	onPictureChanged(path: string, listener: () => void): () => void {
		return this.#live.onPictureChanged(path, listener);
	}

	/** Calls the listener when a moment in a song was added, changed or removed. */
	onSongMomentsChanged(listener: () => void): () => void {
		return this.#live.onSongMomentsChanged(listener);
	}

	/** Calls the listener when what a button or a fader does was added, changed or removed. */
	onControlsChanged(listener: () => void): () => void {
		return this.#live.onControlsChanged(listener);
	}

	/** Calls the listener with each spectrum, until the returned function is called. */
	onSpectrum(listener: (bands: number[]) => void): () => void {
		return this.#live.onSpectrum(listener);
	}

	/** Calls the listener with how loud the sound is, until the returned function is called. */
	onSoundLevel(listener: (level: number | null) => void): () => void {
		return this.#live.onSoundLevel(listener);
	}

	/** Calls the listener with the part of the song that plays, until the returned function is called. */
	onSongPart(listener: (part: SongPart | null) => void): () => void {
		return this.#live.onSongPart(listener);
	}

	/** Calls the listener with what a draft of an effect hears, until the returned function is called. */
	onSignals(draft: string, listener: (heard: Heard) => void): () => void {
		return this.#live.onSignals(draft, listener);
	}

	/** Calls the listener with what a lighting desk sends, until the returned function is called. */
	onDmx(id: IntegrationId, listener: (values: DmxValues) => void): () => void {
		return this.#live.onDmx(id, listener);
	}

	/** Calls the listener with the OSC messages that come, until the returned function is called. */
	onOsc(id: IntegrationId, listener: (live: OscLive) => void): () => void {
		return this.#live.onOsc(id, listener);
	}

	/** Calls the listener with new lines of LedFx's log, and how many were left out before them. */
	onLog(listener: (lines: LogLine[], missed: number) => void): () => void {
		return this.#live.onLog(listener);
	}

	/** Calls the listener about once a second, while the light is drawn. */
	onFrameRate(id: VirtualId, listener: (rate: FrameRate) => void): () => void {
		return this.#live.onFrameRate(id, listener);
	}

	/** LedFx can't be reached, for longer than a moment. */
	get isAway(): boolean {
		return this.#outage.isFelt;
	}

	/** It is away, and that it installs an update is not why. */
	get isLost(): boolean {
		return this.isAway && !this.install.mayBeAway;
	}

	/** Why the last update that LedFx installed itself didn't go. */
	get failedInstall(): string | undefined {
		return this.updates?.last_install?.failure_reason ?? undefined;
	}

	/** What a new light can't be called: LedFx keeps the names of devices for their own lights. */
	get namesOfLights(): string[] {
		return [...this.virtuals, ...this.devices].map(({ name }) => name);
	}

	/** What LedFx found and nobody has said no to. */
	get offers(): Offer[] {
		return this.onNetwork.offers.filter(({ isIgnored }) => !isIgnored);
	}

	virtual(id: VirtualId): Virtual | undefined {
		return this.virtuals.find((virtual) => virtual.id === id);
	}

	device(id: DeviceId): Device | undefined {
		return this.devices.find((device) => device.id === id);
	}

	scene(id: SceneId): Scene | undefined {
		return this.scenes.find((scene) => scene.id === id);
	}

	playlist(id: PlaylistId): Playlist | undefined {
		return this.playlists.find((playlist) => playlist.id === id);
	}

	isPlaying(id: PlaylistId): boolean {
		return this.player?.playlist === id && !this.player.paused;
	}

	venue(id: VenueId): Venue | undefined {
		return this.venues.find((venue) => venue.id === id);
	}

	/** The venue a light is in. */
	venueOf(id: VirtualId): Venue | undefined {
		return this.venues.find((venue) => venue.lights.includes(id));
	}

	integration(id: IntegrationId): Integration | undefined {
		return this.integrations.find((integration) => integration.id === id);
	}

	integrationType(id: string): IntegrationType | undefined {
		return this.integrationTypes.find((type) => type.id === id);
	}

	soundServerType(id: string | undefined): SoundServerKind | undefined {
		return this.soundServerTypes.find((type) => type.id === id);
	}

	hub(id: HubId): Hub | undefined {
		return this.hubs.find((hub) => hub.id === id);
	}

	hubType(id: string): HubType | undefined {
		return this.hubTypes.find((type) => type.id === id);
	}

	deviceType(id: string): DeviceType | undefined {
		return this.deviceTypes.find((type) => type.id === id);
	}

	effectType(id: string): EffectType | undefined {
		return this.effectTypes.find((type) => type.id === id);
	}

	effectName(type: string): string {
		// A saved effect that no light can run has no schema, and still has a name.
		const known = this.effectType(type) ?? this.savedEffects.find(({ id }) => id === type);
		return known?.name ?? type;
	}

	/** What runs there now. */
	effectAt({ light, part }: Place): Effect | null | undefined {
		const effect = this.virtual(light)?.effect;
		return part === undefined ? effect : effect?.parts?.[part];
	}

	/** The first preset with the settings that the effect there has now. */
	matchingPreset({ light: id, part }: Place): PresetId | null | undefined {
		const light = this.virtual(id);
		return part === undefined ? light?.matching_preset_id : light?.matching_part_preset_ids[part];
	}

	/** What a light does now, in a word or two. */
	doing = ({ active, effect }: Virtual): string =>
		active && effect ? this.effectName(effect.type) : m.shared_off();

	/** The fields of a type or of settings. None for one that this LedFx doesn't know. */
	fieldsOf(schema: SettingsSchema | undefined): Field[] {
		if (!schema) return [];
		let fields = this.#fields.get(schema);
		if (!fields) this.#fields.set(schema, (fields = parseFields(schema.schema, schema)));
		return fields;
	}

	effectFields(type: string): Field[] {
		return this.fieldsOf(this.effectType(type));
	}

	/** The devices a light's pixels are on. */
	devicesOf(virtual: Virtual): Device[] {
		return this.devices.filter(({ id }) => virtual.segments.some((part) => part.device_id === id));
	}

	/** What anything with an id is called. */
	nameOf = (id: string): string | undefined =>
		[
			...this.virtuals,
			...this.devices,
			...this.scenes,
			...this.playlists,
			...this.venues,
			...this.integrations
		].find((each) => each.id === id)?.name;

	/** What a setting can refer to, by name. */
	get sources(): Sources {
		return {
			virtuals: optionsByName(this.virtuals),
			scenes: optionsByName(this.scenes),
			playlists: optionsByName(this.playlists)
		};
	}

	/** A part on a device that is gone, or that LedFx couldn't load. Its pixels stay dark. */
	isMissing({ device_id: id }: Segment): boolean {
		return id !== GAP && !this.device(id);
	}

	/** How many LEDs a device has. Undefined for a gap, and as long as nobody knows. */
	pixelsOf(id: Segment['device_id']): number | undefined {
		return (id !== GAP && this.device(id)?.pixels) || undefined;
	}

	/** All of a device, or a gap of one pixel. */
	wholeOf(id: Segment['device_id']): Segment {
		return { device_id: id, start: 0, end: (this.pixelsOf(id) ?? 1) - 1, invert: false };
	}

	/** What is known of a device's shape. Rows that somebody set on its own light go before what it reports. */
	shapeOf({ id, pixels, rows, columns }: Device): Available {
		const own = this.virtuals.find(({ device_id }) => device_id === id);
		const set = Number(own?.config.rows ?? 1);
		if (set > 1 || !rows || !columns) return { id, pixels, rows: set };
		return { id, pixels, rows, columns };
	}

	/** The lights with pixels on a device, its own one first. */
	lightsOn({ id }: Device): Virtual[] {
		return this.virtuals
			.filter((virtual) => virtual.segments.some((part) => part.device_id === id))
			.sort((a, b) => Number(b.device_id === id) - Number(a.device_id === id));
	}

	/** Also after each reconnect: what changed meanwhile was announced to nobody. */
	#readAll(): void {
		this.#rereadSchemas(null);
		for (const topic of TOPICS) void this.refresh(topic);
		for (const presets of this.#presets.values()) presets.readAgain();
	}

	/** isNeeded: without it the app can't begin, and says why. It is read again in any case. */
	#reader(name: string, read: () => Promise<void>, isNeeded = true): () => Promise<void> {
		const isThere = () => {
			delete this.#problems[name];
			this.#missing = this.#missing.filter((each) => each !== name);
			if (this.#missing.length === 0) this.loaded = true;
		};
		let retry: ReturnType<typeof setTimeout>;
		const run = latest(async () => {
			clearTimeout(retry);
			try {
				await read();
				isThere();
			} catch (error) {
				if (isNeeded) this.#problems[name] = messageOf(error);
				else isThere();
				// Without a connection everything is read again once there is one.
				retry = setTimeout(() => this.status === 'ready' && void run(), RETRY_MS);
			}
		});
		return run;
	}
}

/** The LedFx of the app, for every component in it. */
export const [useLedFx, provideLedFx] = createContext<LedFx>();

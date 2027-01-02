// The names the app uses for the generated API types, with ids that can't be mixed up.
import type { components as Live } from './generated/live';
import type { components as V2 } from './generated/v2';

/** The settings of anything: which ones there are is known at run time only, from its schema. */
export type Settings = Record<string, unknown>;

declare const kind: unique symbol;
/** An id LedFx gave. Never make one, take one apart, or show one. */
type Id<Kind extends string> = string & { readonly [kind]: Kind };
export type VirtualId = Id<'virtual'>;
export type DeviceId = Id<'device'>;
/** Of a bridge or a server that devices are behind. */
export type HubId = Id<'hub'>;
export type SceneId = Id<'scene'>;
export type PresetId = Id<'preset'>;
export type PlaylistId = Id<'playlist'>;
export type IntegrationId = Id<'integration'>;
export type VenueId = Id<'venue'>;

/** What a virtual runs. The settings are data for a form: their type depends on the effect. */
export type Effect = Omit<V2['schemas']['UnknownPlugin'], 'available'> & {
	available?: boolean;
	/** The effects that it runs itself, such as the mask of a Blender. None of an effect without any. */
	parts?: Record<string, Effect | null>;
};

/** Where an effect runs: on a light, or as a part of the effect that runs there. */
export interface Place {
	light: VirtualId;
	part?: string;
}

/** Pixels of a device, or of the gaps in a matrix, which are no device's. */
export type Segment = Omit<V2['schemas']['VirtualSegment'], 'device_id'> & {
	device_id: DeviceId | typeof GAP;
};
export const GAP = 'gap';

export type Virtual = Omit<
	V2['schemas']['Virtual'],
	| 'id'
	| 'device_id'
	| 'segments'
	| 'effect'
	| 'matching_preset_id'
	| 'matching_part_preset_ids'
	| 'off_because'
> & {
	id: VirtualId;
	/** The first preset with the settings that its effect has now. */
	matching_preset_id: PresetId | null;
	/** The same for each part that its effect runs itself. */
	matching_part_preset_ids: Record<string, PresetId | null>;
	/** The device whose own virtual this is. */
	device_id: DeviceId | null;
	segments: Segment[];
	effect: Effect | null;
	/** Which light took its place. Null while it is on, and when somebody switched it off. */
	off_because: SwitchedOff | null;
};

/** A light that LedFx switched off, as another took its place. It keeps its effect. */
export type SwitchedOff = Omit<V2['schemas']['SwitchedOff'], 'virtual_id' | 'by_virtual_id'> & {
	virtual_id: VirtualId;
	by_virtual_id: VirtualId;
};

export type { Device } from './v2/devices';
export type { Offer, OnNetwork } from './v2/found';
export type { Behind, Hub } from './v2/hubs';
export type { FoundBroker, FoundMusicAssistant, Speaker } from './v2/integrations';
export type { Removal, SceneRemoval } from './v2/removal';
export type { CoverStyle, NowPlaying, NowPlayingUses, SongAction } from './v2/now-playing';
export type { NewSongMoment, SongMoment } from './v2/song-moments';
export type { Audio, AudioInput } from './v2/audio';
export type { FoundServer, SoundServer } from './sound-servers';
export type { Integration, Trouble } from './v2/integrations';
export type { DmxDraft, DmxEntry, DmxLink, DmxTarget } from './v2/dmx';
export type { OscDraft, OscHeard, OscLink, OscLive } from './v2/osc';
export type { QlcEvent, QlcLink, QlcLinkDraft, QlcWidget } from './v2/qlc';
export type { AcceptedPictures, Picture } from './v2/pictures';
export type { Preset } from './v2/presets';
export type { EffectRecipe, SavedEffect } from './v2/effects';
export type { Player, Playlist, PlaylistItem } from './v2/playlists';
export type { NotSet, Scene, Started } from './v2/scenes';
export type { Palette, Swatch, SwatchKind } from './v2/palette';
export type { Use } from './v2/usage';
export type {
	DeviceType,
	EffectType,
	HubType,
	IntegrationType,
	SettingsKind,
	Schemas,
	SettingsSchema,
	SoundServerKind,
	SoundServerType,
	ConfigSection
} from './v2/schemas';
export type { Imported } from './v2/config';
export type { Venue } from './v2/venues';
export type { InstallStep } from './v2/install';
export type {
	ProblemRecording,
	Release,
	SupportPackage,
	System,
	UpdateReport,
	Updates
} from './v2/system';
export type { FrameRate } from './live';
export type LogLine = Live['schemas']['LogLine'];

/** Some LEDs of a device, in one color. */
export type PatternPart = V2['schemas']['DevicePatternPart'];
export type Problem = V2['schemas']['Problem'];

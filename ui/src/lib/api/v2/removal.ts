// What removing a device, a hub, a light or a scene takes with it. Asking changes nothing.
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type {
	DeviceId,
	HubId,
	IntegrationId,
	PlaylistId,
	SceneId,
	VenueId,
	VirtualId
} from '../types';

type Shown = components['schemas']['Removal'];

/** What removing a device, a hub or a light takes with it. */
export interface Removal {
	/** Other devices that would have no pixels left. */
	devices: DeviceId[];
	/** Other lights that are removed. */
	lights: VirtualId[];
	/** Those that stay, without the pixels that go. */
	shorter: VirtualId[];
	/** Those that stay, with an effect setting back at its default. */
	changed: VirtualId[];
	scenes: SceneId[];
	venues: VenueId[];
	/** The parts of now playing that lose a light. */
	nowPlaying: Shown['now_playing'];
	/** How many DMX links are left without their light. */
	dmxLinks: number;
	/** Faders are set up for it. They stay, without their light. */
	hasControls: boolean;
	/** The integrations that no longer send to it. */
	integrations: IntegrationId[];
}

export interface SceneRemoval {
	/** The playlists that are removed: they have no other scene. */
	playlists: PlaylistId[];
	/** Those that stay, without it. */
	shorter: PlaylistId[];
	/** How many moments in songs start it. They are removed. */
	songMoments: number;
	/** Buttons are set up for it. They stay, without their scene. */
	hasControls: boolean;
	/** What integrations do at the scene, and no longer do. */
	triggers: { from: IntegrationId[]; count: number };
	/** LedFx starts with this scene, or with one of those playlists. */
	isStartup: boolean;
	isStartupPlaylist: boolean;
	isForSilence: boolean;
}

const entries = (list: { entry_ids: string[] }[]) =>
	list.reduce((sum, { entry_ids }) => sum + entry_ids.length, 0);

/** `own`: what is being removed, which LedFx counts among what goes. */
function read(plan: Shown, own: string): Removal {
	const others = <Id extends string>(ids: string[]) => ids.filter((id) => id !== own) as Id[];
	return {
		devices: others(plan.device_ids),
		lights: others(plan.virtual_ids),
		shorter: plan.shortened_virtual_ids as VirtualId[],
		changed: plan.changed_virtual_ids as VirtualId[],
		scenes: plan.scene_ids as SceneId[],
		venues: plan.pad_set_ids as VenueId[],
		nowPlaying: plan.now_playing,
		dmxLinks: entries(plan.dmx_mappings),
		hasControls: plan.control_mapping_ids.length > 0,
		integrations: plan.integration_ids as IntegrationId[]
	};
}

export async function getDeviceRemoval(id: DeviceId): Promise<Removal> {
	const params = { path: { device_id: id } };
	return read(await answer(v2.GET('/api/v2/devices/{device_id}/removal', { params })), id);
}

/** Of a bridge or a server with all devices behind it. */
export async function getHubRemoval(id: HubId): Promise<Removal> {
	const params = { path: { hub_id: id } };
	return read(await answer(v2.GET('/api/v2/hubs/{hub_id}/removal', { params })), id);
}

export async function getLightRemoval(id: VirtualId): Promise<Removal> {
	const params = { path: { virtual_id: id } };
	return read(await answer(v2.GET('/api/v2/virtuals/{virtual_id}/removal', { params })), id);
}

export async function getSceneRemoval(id: SceneId): Promise<SceneRemoval> {
	const params = { path: { scene_id: id } };
	const plan = await answer(v2.GET('/api/v2/scenes/{scene_id}/removal', { params }));
	return {
		playlists: plan.playlist_ids as PlaylistId[],
		shorter: plan.shortened_playlist_ids as PlaylistId[],
		songMoments: plan.song_moment_ids.length,
		hasControls: plan.control_mapping_ids.length > 0,
		triggers: {
			from: plan.integrations.map(({ integration_id }) => integration_id as IntegrationId),
			count: entries(plan.integrations)
		},
		isStartup: plan.startup_scene,
		isStartupPlaylist: plan.startup_playlist,
		isForSilence: plan.silence_scene
	};
}

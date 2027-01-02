// Every request the app makes, one module per family.
import { answer, v2 } from './http';
import {
	addSoundServer,
	findSoundServers,
	getSoundServers,
	removeSoundServer,
	updateSoundServer
} from './sound-servers';
import type {
	NotSet,
	Place,
	Segment,
	Settings,
	Started,
	SwitchedOff,
	Virtual,
	VirtualId
} from './types';
import {
	addIntegration,
	endOfSetUp,
	findBrokers,
	findMusicAssistants,
	getSpeakers,
	getIntegrations,
	removeIntegration,
	setDeskPaused,
	setUpWled,
	setIntegrationActive,
	updateIntegration
} from './v2/integrations';
import { chooseWledEffect, getWledEffects } from './v2/wled-effects';
import { startPart, updatePart } from './v2/parts';
import { addVirtual, addVirtuals, removeVirtual } from './v2/virtuals';
import {
	addSavedEffect,
	changeSavedEffect,
	getEffectNodes,
	getEffectRecipes,
	getSavedEffects,
	getSavedEffectUse,
	removeSavedEffect
} from './v2/effects';
import {
	changeDraft,
	endDraft,
	getDraft,
	moveDraft,
	saveDraft,
	startDraft
} from './v2/effect-drafts';
import { getDmxLinks, removeDmxLink, saveDmxLink, setDmxLinkActive } from './v2/dmx';
import { getOscLinks, removeOscLink, saveOscLink, setOscLinkActive } from './v2/osc';
import {
	addPicture,
	getAcceptedPictures,
	getPictures,
	getPictureGradients,
	getPictureUse,
	removePicture,
	replacePicture
} from './v2/pictures';
import {
	control,
	getPlayer,
	getPlaylists,
	removePlaylist,
	savePlaylist,
	startPlaylist
} from './v2/playlists';
import { chooseInput, getAudio } from './v2/audio';
import { getLicenses } from './v2/licenses';
import { exportConfig, getConfig, importConfig, resetConfig, updateConfig } from './v2/config';
import { controlSong, getNowPlaying, setPlayersAsked, updateNowPlaying } from './v2/now-playing';
import {
	addSongMoment,
	getSongMoments,
	removeSongMoment,
	setSceneOfMoment
} from './v2/song-moments';
import { addSwatch, getPalette, getSwatchUse, removeSwatch, updateSwatch } from './v2/palette';
import { applyPreset, getPresets, removePreset, renamePreset, savePreset } from './v2/presets';
import {
	getQlcEvents,
	getQlcLinks,
	getQlcWidgets,
	removeQlcLink,
	saveQlcLink,
	setQlcLinkActive
} from './v2/qlc';
import {
	addScene,
	addSceneOf,
	getScenes,
	removeScene,
	renameScene,
	retakeScene,
	setScenePicture,
	startScene
} from './v2/scenes';
import { getEffectType, getSchemas } from './v2/schemas';
import {
	addVenue,
	changePads,
	getVenues,
	pressPad,
	releasePads,
	removeVenue,
	setVenueDeskPaused,
	setVenueLights,
	updateVenue
} from './v2/venues';
import {
	addDevice,
	endPattern,
	getDevice,
	getDevices,
	removeDevice,
	searchDevices,
	showPattern,
	updateDevice
} from './v2/devices';
import { getOnNetwork, ignoreOffer } from './v2/found';
import { holdFlash, startFlash } from './v2/flashes';
import { addHub, getBehind, getHubs, removeHub, updateHub } from './v2/hubs';
import { followInstall, startInstall } from './v2/install';
import { cancelJob } from './v2/jobs';
import { pair } from './v2/pairing';
import { getDeviceRemoval, getHubRemoval, getLightRemoval, getSceneRemoval } from './v2/removal';
import {
	checkForUpdate,
	dismissUpdateReport,
	getCrashReportExample,
	getRecording,
	getSupportPackage,
	getSystem,
	getUpdateReport,
	getUpdates,
	removeRecording,
	restart,
	setLightsOff,
	setPaused,
	startRecording,
	stopRecording
} from './v2/system';

/** All or nothing. Settings that aren't in config stay as they are; segments replace the old ones. */
async function updateVirtual(
	id: VirtualId,
	changes: { config?: Settings; segments?: Segment[] }
): Promise<SwitchedOff[]> {
	const { switched_off } = await answer(
		// Which settings there are is known at run time only, from the schema.
		v2.PATCH('/api/v2/virtuals/{virtual_id}', { ...at(id), body: changes as never })
	);
	return switched_off as SwitchedOff[];
}

const at = (id: VirtualId) => ({ params: { path: { virtual_id: id } } });

export const api = {
	virtuals: async () => (await answer(v2.GET('/api/v2/virtuals'))) as Virtual[],
	virtual: async (id: VirtualId) =>
		(await answer(v2.GET('/api/v2/virtuals/{virtual_id}', at(id)))) as Virtual,

	addVirtual,
	updateVirtual,
	removeVirtual,
	lightRemoval: getLightRemoval,
	/** Another with the same parts, settings and effect. It is off, and no other light changes. */
	duplicateLight: async (id: VirtualId, name: string): Promise<VirtualId> => {
		const copy = v2.POST('/api/v2/virtuals/{virtual_id}/duplicate', { ...at(id), body: { name } });
		return (await answer(copy)).id as VirtualId;
	},
	/** All of them, or none. */
	addVirtuals,

	/** On or off. Off keeps the effect. Gives the lights that went off by it. */
	turn: async (id: VirtualId, active: boolean): Promise<SwitchedOff[]> => {
		const { switched_off } = await answer(
			v2.PATCH('/api/v2/virtuals/{virtual_id}', { ...at(id), body: { active }, keepalive: true })
		);
		return switched_off as SwitchedOff[];
	},

	/** The types of the effects that a light has settings of, as it ran them before. */
	effectsBefore: async (id: VirtualId): Promise<string[]> =>
		(await answer(v2.GET('/api/v2/virtuals/{virtual_id}/effect-history', at(id)))).map(
			({ type }) => type
		),

	/** On a light with the settings it last used for it. Gives the lights that went off by it. */
	startEffect: async ({ light: id, part }: Place, type: string): Promise<SwitchedOff[]> => {
		if (part !== undefined) return startPart(id, part, type);
		const { switched_off } = await answer(
			v2.PUT('/api/v2/virtuals/{virtual_id}/effect', { ...at(id), body: { type } })
		);
		return switched_off as SwitchedOff[];
	},

	/** Of this type of effect. LedFx refuses it (409) when another one, or none, runs by now. */
	updateEffect: async ({ light: id, part }: Place, type: string, config: Settings) => {
		// Which settings an effect takes is known at run time only, from its schema.
		const body = { type, config: config as never };
		if (part !== undefined) return updatePart(id, part, body);
		await answer(v2.PATCH('/api/v2/virtuals/{virtual_id}/effect', { ...at(id), body }));
	},

	/** Starts what a virtual does on others too. Those that couldn't are passed over. */
	copyEffect: async (id: VirtualId, targets: VirtualId[]): Promise<Started> => {
		const { not_set, switched_off } = await answer(
			v2.POST('/api/v2/virtuals/{virtual_id}/copy-effect', {
				...at(id),
				body: { virtual_ids: targets }
			})
		);
		return { missed: not_set as NotSet[], switchedOff: switched_off as SwitchedOff[] };
	},

	devices: getDevices,
	device: getDevice,
	addDevice,
	updateDevice,
	deviceRemoval: getDeviceRemoval,
	hubRemoval: getHubRemoval,
	removeDevice,
	showPattern,
	endPattern,
	searchDevices,
	hubs: getHubs,
	addHub,
	updateHub,
	removeHub,
	behind: getBehind,
	pair,
	onNetwork: getOnNetwork,
	ignoreOffer,
	presets: getPresets,
	applyPreset,
	savePreset,
	renamePreset,
	removePreset,
	scenes: getScenes,
	addScene,
	addSceneOf,
	retakeScene,
	startScene,
	renameScene,
	setScenePicture,
	removeScene,
	sceneRemoval: getSceneRemoval,
	playlists: getPlaylists,
	savePlaylist,
	removePlaylist,
	startPlaylist,
	player: getPlayer,
	control,
	venues: getVenues,
	addVenue,
	updateVenue,
	changePads,
	setVenueLights,
	removeVenue,
	pressPad,
	releasePads,
	integrations: getIntegrations,
	addIntegration,
	updateIntegration,
	setIntegrationActive,
	removeIntegration,
	qlcEvents: getQlcEvents,
	qlcLinks: getQlcLinks,
	qlcWidgets: getQlcWidgets,
	dmxLinks: getDmxLinks,
	saveDmxLink,
	setDmxLinkActive,
	removeDmxLink,
	oscLinks: getOscLinks,
	saveOscLink,
	setOscLinkActive,
	removeOscLink,
	setUpWled,
	endOfSetUp,
	wledEffects: getWledEffects,
	chooseWledEffect,
	setDeskPaused,
	setVenueDeskPaused,
	/** It goes on with its effect, whatever the desk does. */
	setLightDeskPaused: async (id: VirtualId, dmx_paused: boolean) => {
		await answer(v2.PATCH('/api/v2/virtuals/{virtual_id}', { ...at(id), body: { dmx_paused } }));
	},
	saveQlcLink,
	setQlcLinkActive,
	removeQlcLink,
	audio: getAudio,
	chooseInput,
	nowPlaying: getNowPlaying,
	updateNowPlaying,
	setPlayersAsked,
	controlSong,
	songMoments: getSongMoments,
	addSongMoment,
	setSceneOfMoment,
	removeSongMoment,
	soundServers: getSoundServers,
	addSoundServer,
	updateSoundServer,
	removeSoundServer,
	findSoundServers,
	findBrokers,
	findMusicAssistants,
	speakers: getSpeakers,
	pictures: getPictures,
	acceptedPictures: getAcceptedPictures,
	pictureUse: getPictureUse,
	pictureGradients: getPictureGradients,
	addPicture,
	replacePicture,
	removePicture,
	palette: getPalette,
	swatchUse: getSwatchUse,
	addSwatch,
	updateSwatch,
	removeSwatch,
	config: getConfig,
	updateConfig,
	exportConfig,
	importConfig,
	resetConfig,
	system: getSystem,
	crashReportExample: getCrashReportExample,
	supportPackage: getSupportPackage,
	recording: getRecording,
	startRecording,
	stopRecording,
	removeRecording,
	licenses: getLicenses,
	setLightsOff,
	startFlash,
	holdFlash,
	setPaused,
	restart,
	updates: getUpdates,
	checkForUpdate,
	startInstall,
	followInstall,
	cancelJob,
	schemas: getSchemas,
	effectType: getEffectType,

	savedEffects: getSavedEffects,
	addSavedEffect,
	changeSavedEffect,
	removeSavedEffect,
	savedEffectUse: getSavedEffectUse,
	effectRecipes: getEffectRecipes,
	effectNodes: getEffectNodes,
	draft: getDraft,
	startDraft,
	changeDraft,
	moveDraft,
	saveDraft,
	endDraft,
	updateReport: getUpdateReport,
	dismissUpdateReport
};

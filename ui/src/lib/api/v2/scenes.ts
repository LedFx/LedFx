import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { Effect, SceneId, Settings, SwitchedOff, VirtualId } from '../types';

/** What a scene does with a light. */
export type SceneEntry = { virtual_id: VirtualId } & (
	| { action: 'activate'; effect: Effect | null }
	| { action: 'stop' | 'forceblack' }
);

export type Scene = Omit<components['schemas']['Scene'], 'id' | 'virtuals' | 'image'> & {
	id: SceneId;
	/** Its own picture, by its path or its address on the web. Empty: what its lights show. */
	picture: string;
	/** Without the lights that it leaves alone. */
	virtuals: SceneEntry[];
};

/** A light that didn't get what a scene, or a copy, had for it. */
export type NotSet = Omit<components['schemas']['VirtualNotSet'], 'virtual_id'> & {
	virtual_id: VirtualId;
};

/** What came of starting something on several lights. */
export interface Started {
	/** Didn't get theirs. The others did. */
	missed: NotSet[];
	/** Went off for those that did. */
	switchedOff: SwitchedOff[];
}

/** What LedFx has where a scene has no picture of its own: the name of an icon, for the classic page. */
const NO_PICTURE = 'Wallpaper';

/** The classic page writes "image:" before a picture, and "file:///" before one of your own. */
export function pictureOf(image: string): string {
	const path = image.replace(/^image:/, '').replace(/^file:\/\/\//, '');
	const isPicture = path !== image || /^\w+:\/\/|\.(png|jpe?g|gif|webp|bmp|tiff?|ico)$/i.test(path);
	return isPicture ? path : '';
}

const at = (id: SceneId) => ({ params: { path: { scene_id: id } } });

export async function getScenes(): Promise<Scene[]> {
	const scenes = await answer(v2.GET('/api/v2/scenes'));
	return scenes.map(({ image, ...scene }) => ({
		...scene,
		id: scene.id as SceneId,
		picture: pictureOf(image),
		virtuals: scene.virtuals.filter(({ action }) => action !== 'ignore') as SceneEntry[]
	}));
}

/** Keeps what these lights do now. */
export async function addScene(name: string, lights: VirtualId[]): Promise<void> {
	await answer(v2.POST('/api/v2/scenes', { body: { name, virtual_ids: lights } }));
}

/** A scene in which these lights all show this, whatever they do now. */
export async function addSceneOf(
	name: string,
	lights: VirtualId[],
	effect: { type: string; config: Settings }
): Promise<SceneId> {
	const virtuals = lights.map((id) => ({ virtual_id: id, action: 'activate' as const, effect }));
	return (await answer(v2.POST('/api/v2/scenes', { body: { name, virtuals } }))).id as SceneId;
}

/** Puts what these lights do now in a scene, instead of what it had, and names it so. */
export async function retakeScene(id: SceneId, name: string, lights: VirtualId[]): Promise<void> {
	const body = { name, virtual_ids: lights };
	await answer(v2.POST('/api/v2/scenes/{scene_id}/snapshot', { ...at(id), body }));
}

export async function startScene(id: SceneId): Promise<Started> {
	const { not_set, switched_off } = await answer(
		v2.POST('/api/v2/scenes/{scene_id}/activate', at(id))
	);
	return { missed: not_set as NotSet[], switchedOff: switched_off as SwitchedOff[] };
}

export async function renameScene(id: SceneId, name: string): Promise<void> {
	await answer(v2.PATCH('/api/v2/scenes/{scene_id}', { ...at(id), body: { name } }));
}

/** An empty path: what its lights show. */
export async function setScenePicture(id: SceneId, path: string): Promise<void> {
	const image = path ? `image:${path}` : NO_PICTURE;
	await answer(v2.PATCH('/api/v2/scenes/{scene_id}', { ...at(id), body: { image } }));
}

/** A playlist that has no other scene goes with it. */
export async function removeScene(id: SceneId): Promise<void> {
	await answer(v2.DELETE('/api/v2/scenes/{scene_id}', at(id)));
}

import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { Effect, SceneId, VirtualId } from '../types';

/** What a scene does with a light. */
export type SceneEntry = { virtual_id: VirtualId } & (
	| { action: 'activate'; effect: Effect | null }
	| { action: 'stop' | 'forceblack' }
);

export type Scene = Omit<components['schemas']['Scene'], 'id' | 'virtuals'> & {
	id: SceneId;
	/** Without the lights that it leaves alone. */
	virtuals: SceneEntry[];
};

/** A light that didn't get what a scene, or a copy, had for it. */
export type NotSet = Omit<components['schemas']['VirtualNotSet'], 'virtual_id'> & {
	virtual_id: VirtualId;
};

const at = (id: SceneId) => ({ params: { path: { scene_id: id } } });

export async function getScenes(): Promise<Scene[]> {
	const scenes = await answer(v2.GET('/api/v2/scenes'));
	return scenes.map((scene) => ({
		...scene,
		id: scene.id as SceneId,
		virtuals: scene.virtuals.filter(({ action }) => action !== 'ignore') as SceneEntry[]
	}));
}

/** Keeps what these lights do now. */
export async function addScene(name: string, lights: VirtualId[]): Promise<void> {
	await answer(v2.POST('/api/v2/scenes', { body: { name, virtual_ids: lights } }));
}

/** Puts what these lights do now in a scene, instead of what it had, and names it so. */
export async function retakeScene(id: SceneId, name: string, lights: VirtualId[]): Promise<void> {
	const body = { name, virtual_ids: lights };
	await answer(v2.POST('/api/v2/scenes/{scene_id}/snapshot', { ...at(id), body }));
}

/** Gives the lights that didn't get theirs. The others did. */
export async function startScene(id: SceneId): Promise<NotSet[]> {
	const { not_set } = await answer(v2.POST('/api/v2/scenes/{scene_id}/activate', at(id)));
	return not_set as NotSet[];
}

export async function renameScene(id: SceneId, name: string): Promise<void> {
	await answer(v2.PATCH('/api/v2/scenes/{scene_id}', { ...at(id), body: { name } }));
}

/** A playlist that has no other scene goes with it. */
export async function removeScene(id: SceneId): Promise<void> {
	await answer(v2.DELETE('/api/v2/scenes/{scene_id}', at(id)));
}

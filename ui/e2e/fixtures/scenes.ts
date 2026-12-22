import type { APIRequestContext } from '@playwright/test';

/** A scene that starts an effect on one light. */
export async function addScene(
	request: APIRequestContext,
	name: string,
	virtual_id: string,
	type: string
): Promise<string> {
	const virtuals = [{ virtual_id, action: 'activate', effect: { type, config: {} } }];
	const answer = await request.post('/api/v2/scenes', { data: { name, virtuals } });
	return ((await answer.json()) as { id: string }).id;
}

export const startScene = (request: APIRequestContext, id: string) =>
	request.post(`/api/v2/scenes/${id}/activate`);

export const removeScene = (request: APIRequestContext, id: string) =>
	request.delete(`/api/v2/scenes/${id}`);

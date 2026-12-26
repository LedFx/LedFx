// The servers that LedFx takes sound from. API v2 has the same routes for each type.
import { ApiError } from './errors';
import type { components } from './generated/v2';
import { answer, v2 } from './http';
import type { Settings } from './types';
import { runJob } from './v2/jobs';
import type { SoundServerType } from './v2/schemas';

export interface SoundServer {
	/** Where its page is. Servers of two types can have one `id`. */
	key: string;
	/** LedFx makes it when the server is added, and it stays. */
	id: string;
	type: SoundServerType;
	name: string;
	/** The `id` of its input. */
	input: string;
	config: Settings;
	/** Settings that hold a secret LedFx doesn't show, such as a login in the address. */
	secrets: string[];
}

export interface FoundServer {
	name: string;
	address: string;
	/** Of the one that LedFx already has with this address: the `key` of its page. */
	key: string | null;
}

const LISTS = {
	sendspin: '/api/v2/sendspin-servers',
	snapcast: '/api/v2/snapcast-servers'
} as const satisfies Record<SoundServerType, string>;
const keyOf = (type: SoundServerType, id: string) => `${type}:${id}`;
const at = ({ id }: SoundServer) => ({ params: { path: { server_id: id } } });

export async function getSoundServers(): Promise<SoundServer[]> {
	const types = Object.keys(LISTS) as SoundServerType[];
	return (await Promise.all(types.map(serversOf))).flat();
}

async function serversOf(type: SoundServerType): Promise<SoundServer[]> {
	try {
		const servers = await answer(v2.GET(LISTS[type]));
		return servers.map((server) => {
			const {
				id,
				input_id: input,
				secrets_set = [],
				...config
			} = server as typeof server & {
				secrets_set?: string[];
			};
			const { name } = config;
			return { key: keyOf(type, id), id, type, name, input, config, secrets: secrets_set };
		});
	} catch (error) {
		if (error instanceof ApiError && error.status === 503) return []; // this LedFx can't use it
		throw error;
	}
}

/** Gives the `id` of its input. */
export async function addSoundServer(type: SoundServerType, config: Settings): Promise<string> {
	return (await answer(v2.POST(LISTS[type], { body: config as never }))).input_id;
}

export async function updateSoundServer(server: SoundServer, changes: Settings): Promise<void> {
	const body = changes as never;
	await answer(v2.PATCH(`${LISTS[server.type]}/{server_id}`, { ...at(server), body }));
}

export async function removeSoundServer(server: SoundServer): Promise<void> {
	await answer(v2.DELETE(`${LISTS[server.type]}/{server_id}`, at(server)));
}

type Announced = components['schemas']['FoundSendspinServer'];

/**
 * Searches the network for Sendspin servers, and adds none. Resolves when the search is over.
 * tell: gets all that were found so far, again and again.
 */
export async function findSoundServers(
	tell: (found: FoundServer[]) => void,
	signal: AbortSignal
): Promise<void> {
	await runJob(
		(signal) => answer(v2.POST('/api/v2/discovery/sendspin', { signal })),
		(each): each is Announced => 'server_url' in each,
		(found) =>
			tell(
				found.map(({ name, server_url, server_id }) => ({
					name,
					address: server_url,
					key: server_id === null ? null : keyOf('sendspin', server_id)
				}))
			),
		signal
	);
}

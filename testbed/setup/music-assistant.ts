// Music Assistant's API: https://www.music-assistant.io/api/, and its own page at /api-docs
import { ACCOUNT } from './accounts.ts';

interface Player {
	name: string;
	player_id: string;
	/** Not while it is gone. */
	available: boolean;
	playback_state: string;
	/** "none" if it has no volume. */
	volume_control: string;
	mute_control: string;
	volume_level: number | null;
	volume_muted: boolean | null;
	group_volume: number;
	/** With itself, and empty without a group. */
	group_members: string[];
}

export class MusicAssistant {
	#url: string;
	#token: string | undefined;

	constructor(url: string) {
		this.#url = url;
	}

	async #post<T>(path: string, data: object): Promise<T> {
		const answer = await fetch(`${this.#url}${path}`, {
			method: 'POST',
			headers: {
				'content-type': 'application/json',
				...(this.#token && { authorization: `Bearer ${this.#token}` })
			},
			body: JSON.stringify(data)
		});
		const text = await answer.text();
		if (!answer.ok) throw new Error(`${path} ${JSON.stringify(data)}: ${answer.status} ${text}`);
		return (text === '' ? null : JSON.parse(text)) as T;
	}

	/** Such as "players/all". */
	do<T>(command: string, args: object = {}): Promise<T> {
		return this.#post('/api', { command, args });
	}

	async logIn(): Promise<void> {
		const body = { provider_id: 'builtin', credentials: ACCOUNT };
		this.#token = (await this.#post<{ token: string }>('/auth/login', body)).token;
	}

	/** Makes the user, and adds the folder with the test music. */
	async setUp(): Promise<void> {
		const names = { display_name: 'Test bed', device_name: 'Test bed' };
		this.#token = (await this.#post<{ token: string }>('/setup', { ...ACCOUNT, ...names })).token;
		const { flow_id } = await this.do<{ flow_id: string }>('config/providers/setup', {
			provider_domain: 'filesystem_local'
		});
		await this.do('config/flows/submit', {
			flow_id,
			values: { content_type: 'music', path: '/media/testbed' }
		});
		// Its own speakers for trying things out, which take the music and make no sound.
		await this.do('config/providers/setup', { provider_domain: '_demo_sendspin_clients' });
		await this.do('config/onboard_complete');
	}

	/** The one to paste into another program, as its profile page makes them. */
	makeToken(name: string): Promise<string> {
		return this.do('auth/token/create', { name });
	}

	/** Plays the test music on the speaker with this name. */
	async playOn(name: string): Promise<void> {
		const { player_id: queue_id } = await this.player(name);
		const media = [await this.#testMusic()];
		await this.do('player_queues/play_media', { queue_id, media, option: 'replace' });
	}

	/** It reads the folder by itself, some seconds after it has started. */
	async #testMusic(): Promise<string> {
		for (let left = 60; left > 0; left--) {
			const [track] = await this.do<{ uri: string }[]>('music/tracks/library_items');
			if (track) return track.uri;
			await new Promise((wake) => setTimeout(wake, 500));
		}
		throw new Error('Music Assistant has not found the test music');
	}

	async player(name: string): Promise<Player> {
		const all = await this.do<Player[]>('players/all');
		const player = all.find((each) => each.available && each.name === name);
		if (!player)
			throw new Error(
				`Music Assistant has no "${name}": ${all.map((each) => each.name).join(', ')}`
			);
		return player;
	}
}

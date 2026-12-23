// Music Assistant's API: https://www.music-assistant.io/api/, and its own page at /api-docs
import { ACCOUNT } from './accounts.ts';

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
		await this.do('config/onboard_complete');
	}
}

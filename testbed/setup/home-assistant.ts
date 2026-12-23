// Home Assistant's first steps, through the API that its own pages use:
// https://developers.home-assistant.io/docs/auth_api and .../docs/api/rest
import { ACCOUNT } from './accounts.ts';

export interface State {
	entity_id: string;
	state: string;
	attributes: Record<string, unknown> & { friendly_name?: string };
}

export class HomeAssistant {
	#url: string;
	#token: string | undefined;

	constructor(url: string) {
		this.#url = url;
	}

	async call<T>(method: string, path: string, data?: object): Promise<T> {
		const answer = await fetch(`${this.#url}${path}`, {
			method,
			headers: {
				'content-type': 'application/json',
				...(this.#token && { authorization: `Bearer ${this.#token}` })
			},
			body: data && JSON.stringify(data)
		});
		const text = await answer.text();
		if (!answer.ok) throw new Error(`${method} ${path}: ${answer.status} ${text}`);
		return JSON.parse(text) as T;
	}

	/** With the code that it gives after a log-in, and for a new user. */
	async #useCode(code: string): Promise<void> {
		const body = new URLSearchParams({
			grant_type: 'authorization_code',
			client_id: this.#url,
			code
		});
		const answer = await fetch(`${this.#url}/auth/token`, { method: 'POST', body });
		if (!answer.ok) throw new Error(`No token: ${answer.status} ${await answer.text()}`);
		this.#token = ((await answer.json()) as { access_token: string }).access_token;
	}

	async logIn(): Promise<void> {
		const start = {
			client_id: this.#url,
			redirect_uri: this.#url,
			handler: ['homeassistant', null]
		};
		const { flow_id } = await this.call<{ flow_id: string }>('POST', '/auth/login_flow', start);
		const { result } = await this.call<{ result: string }>('POST', `/auth/login_flow/${flow_id}`, {
			client_id: this.#url,
			...ACCOUNT
		});
		await this.#useCode(result);
	}

	/** Makes the user, and answers the questions of a first start. */
	async setUp(): Promise<void> {
		const { auth_code } = await this.call<{ auth_code: string }>('POST', '/api/onboarding/users', {
			name: 'Test bed',
			language: 'en',
			client_id: this.#url,
			...ACCOUNT
		});
		await this.#useCode(auth_code);
		await this.call('POST', '/api/onboarding/core_config');
		await this.call('POST', '/api/onboarding/analytics');
		await this.call('POST', '/api/onboarding/integration', {
			client_id: this.#url,
			redirect_uri: this.#url
		});
	}

	async addMqtt(broker: string): Promise<void> {
		const flows = '/api/config/config_entries/flow';
		const { flow_id } = await this.call<{ flow_id: string }>('POST', flows, { handler: 'mqtt' });
		const made = await this.call<{ type: string }>('POST', `${flows}/${flow_id}`, {
			broker,
			port: 1883,
			...ACCOUNT,
			other_settings: { set_client_cert: false, set_ca_cert: 'off' }
		});
		if (made.type !== 'create_entry') throw new Error(`No MQTT: ${JSON.stringify(made)}`);
	}

	states(): Promise<State[]> {
		return this.call('GET', '/api/states');
	}

	/** Such as "light", "turn_on". */
	act(domain: string, service: string, data: object): Promise<unknown> {
		return this.call('POST', `/api/services/${domain}/${service}`, data);
	}
}

export async function setUpHomeAssistant(url: string): Promise<void> {
	const home = new HomeAssistant(url);
	await home.setUp();
	await home.addMqtt('mosquitto');
}

import { type APIRequestContext, expect, test as base } from '@playwright/test';
import { execFileSync, spawnSync } from 'node:child_process';
import { monotonicMs } from '../wall/lights.ts';
import { PORTS } from '../testbed.ts';
import { FrameReader, type Recording } from './frames.ts';

export { expect } from '@playwright/test';

export const LEDFX = `http://localhost:${PORTS.LedFx}`;
export const WALL = `http://localhost:${PORTS['Pixel wall']}`;

/** For a Single Color that shows as it was asked for. */
export const COLOR = {
	brightness: 1,
	background_brightness: 0,
	mirror: false,
	flip: false,
	blur: 0
};

/** Runs a command in a service, and gives what it prints. */
export const inside = (service: string, command: string[]): string =>
	execFileSync('docker', ['exec', `ledfx-testbed-${service}-1`, ...command], {
		encoding: 'utf8',
		stdio: 'pipe'
	});

/** What OpenRGB shows on its keyboard, a color for each key. */
export function keyboard(): string[] {
	const script = `import json; from openrgb import OpenRGBClient
print(json.dumps(['#%02x%02x%02x' % (c.red, c.green, c.blue) for c in OpenRGBClient('openrgb').devices[0].colors]))`;
	return JSON.parse(inside('ledfx', ['/env/bin/python', '-c', script]));
}

/** What a service wrote since a time. */
export const logged = (service: string, since: Date): string => {
	const args = ['logs', '--since', since.toISOString(), `ledfx-testbed-${service}-1`];
	const { stdout, stderr, status, error } = spawnSync('docker', args, { encoding: 'utf8' });
	if (status !== 0) throw error ?? new Error(`No log of ${service}: ${stderr}`);
	return stdout + stderr;
};

/** For what only runs when it was asked for. */
export const isRunning = (service: string): boolean =>
	execFileSync('docker', ['ps', '--quiet', '--filter', `name=^ledfx-testbed-${service}-1$`])
		.length > 0;

/**
 * Pulls a service's plug: it is gone from the network, as a lamp without power. Gives a function that
 * plugs it in again, and says when that was, on the clock of monotonicMs.
 */
export function unplug(service: string): () => number {
	const docker = (command: string) =>
		execFileSync('docker', [command, `ledfx-testbed-${service}-1`], { stdio: 'pipe' });
	docker('kill');
	return () => {
		const atMs = monotonicMs();
		docker('start');
		return atMs;
	};
}

type Settings = Record<string, unknown>;

const BEHIND_HUBS = ['hue', 'openrgb'];

/** LedFx through its API, for what a test needs but isn't about. */
export class LedFx {
	#request: APIRequestContext;
	constructor(request: APIRequestContext) {
		this.#request = request;
	}

	async call(method: string, path: string, data?: unknown) {
		const answer = await this.#request.fetch(`${LEDFX}${path}`, { method, data });
		const body = await answer.json().catch(() => undefined);
		// v1 can refuse with 200, and say so in the status.
		expect(
			answer.ok() && body?.status !== 'failed',
			`${method} ${path}: ${JSON.stringify(body)}`
		).toBe(true);
		return body;
	}

	/**
	 * Adds a device, and gives the id of its light. For one behind a bridge or a server, ip_address is
	 * where that is, which is added first.
	 */
	async addDevice(type: string, { ip_address, ...config }: Settings): Promise<string> {
		const body = BEHIND_HUBS.includes(type)
			? { type, hub_id: await this.#addHub(type, ip_address), config }
			: { type, config: { ...config, ip_address } };
		return (await this.call('POST', '/api/v2/devices', body)).own_virtual_id;
	}

	async #addHub(type: string, address: unknown): Promise<string> {
		if (type !== 'hue') return (await this.call('POST', '/api/v2/hubs', { type, address })).id;
		const { id } = await this.call('POST', '/api/v2/pairing', { type, address });
		return (await this.jobDone(id)).hub_id;
	}

	/** Waits until a job has succeeded, and gives its result. */
	async jobDone(id: string) {
		const job = () => this.call('GET', `/api/v2/jobs/${id}`);
		await expect.poll(async () => (await job()).status, { timeout: 45_000 }).toBe('succeeded');
		return (await job()).result;
	}

	/** A strip of 50 LEDs on the wall, over DDP: the plainest light there is. Gives its light. */
	addShelf(): Promise<string> {
		return this.addDevice('ddp', { name: 'Shelf', ip_address: 'wall', pixel_count: 50 });
	}

	/** @param parts the effects that this one runs itself, such as the mask of a Blender */
	setEffect(light: string, type: string, config: Settings, parts?: Settings) {
		return this.call('PUT', `/api/v2/virtuals/${light}/effect`, { type, config, parts });
	}

	addSendspin(name: string, server_url: string) {
		return this.call('POST', '/api/v2/sendspin-servers', { name, server_url });
	}

	/** Covers a device with two lights: red from its first pixel on, and blue from the one at "at" on. */
	async addHalves(ownLight: string, at: number, count: number) {
		const { device_id } = await this.light(ownLight);
		for (const [name, start, end, color] of [
			['First', 0, at - 1, '#ff0000'],
			['Rest', at, count - 1, '#0000ff']
		] as const) {
			const segments = [{ device_id, start, end }];
			const { id } = await this.call('POST', '/api/v2/virtuals', { config: { name }, segments });
			await this.setEffect(id, 'single_color', { ...COLOR, color });
		}
	}

	/** A scene that gives one light one color. */
	async addScene(name: string, light: string, color: string): Promise<{ id: string }> {
		const effect = { type: 'single_color', config: { ...COLOR, color } };
		const virtuals = [{ virtual_id: light, action: 'activate', effect }];
		return this.call('POST', '/api/v2/scenes', { name, virtuals });
	}

	activateScene(id: string) {
		return this.call('POST', `/api/v2/scenes/${id}/activate`);
	}

	async light(id: string): Promise<{ active: boolean; pixel_count: number; device_id: string }> {
		return this.call('GET', `/api/v2/virtuals/${id}`);
	}

	setOn(light: string, active: boolean) {
		return this.call('PATCH', `/api/v2/virtuals/${light}`, { active });
	}

	/** Does what makes LedFx restart, and waits until it is gone and back. */
	async restartBy(action: () => Promise<unknown>) {
		const answers = () =>
			this.#request.get(`${LEDFX}/api/v2/system`, { timeout: 1000 }).then(
				(answer) => answer.ok(),
				() => false
			);
		await action();
		await expect.poll(answers, { intervals: [50] }).toBe(false);
		await expect.poll(answers, { timeout: 45_000 }).toBe(true);
	}

	/** Leaves it as it started. */
	async clear() {
		const kinds = [
			'integrations',
			'sendspin-servers',
			'snapcast-servers',
			'pad-sets',
			'scenes',
			'devices',
			'hubs'
		];
		for (const kind of kinds) {
			for (const { id } of await this.call('GET', `/api/v2/${kind}`)) {
				await this.call('DELETE', `/api/v2/${kind}/${id}`);
			}
		}
	}
}

/** What arrived at the lights. */
export class Wall {
	#request: APIRequestContext;
	constructor(request: APIRequestContext) {
		this.#request = request;
	}

	/** The colors of a light, as #rrggbb. */
	async pixels(name: string): Promise<string[]> {
		const answer = await this.#request.get(`${WALL}/lights/${name}`);
		return answer.ok() ? (await answer.json()).rgb : [];
	}

	/** Waits until a light has one color. */
	becomes(name: string, count: number, color: string) {
		return this.shows(name, [[count, color]]);
	}

	/**
	 * Waits until a light has these colors, each for so many pixels.
	 * DMX comes in whole universes: more may follow, all black.
	 */
	async shows(name: string, parts: [count: number, color: string][]) {
		const count = parts.reduce((sum, [each]) => sum + each, 0);
		await expect
			.poll(
				async () => {
					const all = await this.pixels(name);
					const isRestDark = all.slice(count).every((each) => each === '#000000');
					return summary(isRestDark ? all.slice(0, count) : all);
				},
				{ message: `${name} on the wall` }
			)
			.toBe(parts.map(([each, color]) => `${each} × ${color}`).join(', '));
	}

	/** Every whole picture that comes for a light in so many seconds. */
	async record(name: string, seconds: number): Promise<Recording> {
		const reader = await FrameReader.open(`${WALL}/frames/${name}`);
		await new Promise((done) => setTimeout(done, seconds * 1000));
		return reader.stop();
	}

	/** Fails when something came since the last clear() or restart that breaks its protocol. */
	async expectNoneMalformed() {
		const wrong = (await this.lights()).filter(({ malformed }) => malformed > 0);
		expect(wrong, 'packets that don’t keep to their protocol').toEqual([]);
	}

	/** Waits until it is back, after its plug was pulled. */
	async isBack() {
		const answers = () => this.lights().then(Boolean, () => false);
		await expect.poll(answers, { intervals: [100] }).toBe(true);
	}

	/** What the WLED on the wall is told with its own API. */
	tellWled(path: string, data: unknown) {
		const script = `fetch('http://127.0.0.1${path}', { method: 'POST', body: process.argv[1] })`;
		inside('wall', ['node', '-e', script, JSON.stringify(data)]);
	}

	/** The Hue bridge: needs its button pressed or not, has it pressed, or forgets everyone. */
	bridge(what: 'locked' | 'open' | 'press' | 'forget') {
		return this.#request.put(`${WALL}/hue/${what}`);
	}

	/** Whether the WLED's web server takes anyone. Its pixels work either way. */
	setWledAnswers(on: boolean) {
		return this.#request.put(`${WALL}/wled/${on ? 'on' : 'off'}`);
	}

	async lights(): Promise<{ name: string; ageMs: number; malformed: number; firstAtMs: number }[]> {
		return (await this.#request.get(`${WALL}/lights`)).json();
	}

	/** Waits until nothing comes for a light any more. */
	async goesSilent(name: string) {
		const ageMs = async () => {
			return (await this.lights()).find((light) => light.name === name)?.ageMs ?? 0;
		};
		await expect.poll(ageMs, { message: `${name} on the wall` }).toBeGreaterThan(1500);
	}

	clear() {
		return this.#request.delete(`${WALL}/lights`);
	}
}

/** From the first pixel on, such as "60 × #ff0000, 140 × #0000ff". */
function summary(colors: string[]): string {
	const runs: { color: string; count: number }[] = [];
	for (const color of colors) {
		const last = runs.at(-1);
		if (last?.color === color) last.count++;
		else runs.push({ color, count: 1 });
	}
	return runs.map(({ color, count }) => `${count} × ${color}`).join(', ');
}

const hasPage = () => inside('ledfx', ['ls', '/ledfx/ledfx']).split('\n').includes('web');

/**
 * Each test starts and ends without devices, and with an empty wall. What LedFx sent there has to be
 * right.
 */
export const test = base.extend<{ ledfx: LedFx; wall: Wall }>({
	page: async ({ page }, use, { skip }) => {
		skip(!hasPage(), 'It goes through the web page, which is not built.');
		const errors: string[] = [];
		page.on('pageerror', (error) => errors.push(error.stack ?? error.message));
		await use(page);
		expect(errors, 'errors that nothing in the page caught').toEqual([]);
	},
	ledfx: async ({ request }, use) => {
		const ledfx = new LedFx(request);
		await ledfx.clear();
		await use(ledfx);
		await ledfx.clear();
	},
	wall: async ({ request, ledfx }, use) => {
		void ledfx; // its devices go first: nothing sends to the wall any more
		const wall = new Wall(request);
		await wall.clear();
		await use(wall);
		await wall.expectNoneMalformed();
	}
});

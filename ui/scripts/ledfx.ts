// Starts a throwaway LedFx for tests, for recording API answers, and for development.
//
// It runs from the checkout that holds this folder, or from LEDFX_DIR, with its .venv, on a copy of a config, bound to
// loopback, with crash reports and update checks off. Unless scripts/isolated.sh wraps it, it is
// still on the host's network, so the config must have only dummy devices.
import { spawn } from 'node:child_process';
import { cpSync, existsSync, mkdtempSync, openSync, readFileSync, rmSync } from 'node:fs';
import { connect, createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';

export const FIXTURE_CONFIG = resolve(import.meta.dirname, '../e2e/fixtures/ledfx-config.json');

/** Of LedFx 2.3.6, with ids made from names, and with references to things that are gone. */
export const OLD_CONFIG = resolve(import.meta.dirname, '../e2e/fixtures/old-config.json');

/** What a response holds, as the type that LedFx's spec gives it. */
export const json = <T>(response: Response): Promise<T> => response.json();

export function ledfxDir() {
	const dir = resolve(process.env.LEDFX_DIR ?? join(import.meta.dirname, '../..'));
	if (!existsSync(join(dir, '.venv')) || !existsSync(join(dir, 'ledfx/__main__.py'))) {
		throw new Error(
			`Run "uv sync" in ${dir}, or set LEDFX_DIR to a LedFx checkout where it has run.`
		);
	}
	return dir;
}

export function ledfxPython(platform = process.platform) {
	const python = platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python';
	return join(ledfxDir(), python);
}

/** A free port on loopback. */
function freePort() {
	return new Promise<number>((done, fail) => {
		const server = createServer();
		server.once('error', fail);
		server.listen(0, '127.0.0.1', () => {
			const address = server.address();
			if (!address || typeof address === 'string') return fail(new Error('No free port.'));
			server.close(() => done(address.port));
		});
	});
}

/** Whether somebody listens at a port on loopback. */
function listens(port: number) {
	return new Promise<boolean>((done) => {
		const socket = connect(port, '127.0.0.1');
		socket.once('error', () => done(false));
		socket.once('connect', () => {
			socket.destroy();
			done(true);
		});
	});
}

/** What of a config file says whether it could reach something real. */
interface Config {
	devices?: { type: string }[];
	integrations?: unknown[];
	scan_on_startup?: boolean;
}

function assertOnlyDummies(configFile: string) {
	const config: Config = JSON.parse(readFileSync(configFile, 'utf8'));
	const real = (config.devices ?? []).filter((device) => device.type !== 'dummy');
	if (real.length || config.integrations?.length || config.scan_on_startup) {
		throw new Error(`${configFile} has more than dummy devices; refusing to start LedFx with it.`);
	}
}

interface Options {
	config?: string;
	port?: number;
	/** The folder of the page. As it is, what "npm run build" made here, also when LEDFX_DIR is another checkout. */
	page?: string;
	/** A folder with more languages for what LedFx says. */
	languages?: string;
	/** A folder with fullchain.pem and privkey.pem, with which LedFx is at secureUrl too. */
	certificate?: string;
}
export interface Running {
	url: string;
	secureUrl: string;
	port: number;
	configDir: string;
	stop: () => Promise<void>;
	kill: () => boolean;
}
const PAGE = resolve(import.meta.dirname, '../../ledfx/web');

export async function startLedfx({
	config = FIXTURE_CONFIG,
	port: wanted,
	page = PAGE,
	languages,
	certificate
}: Options = {}): Promise<Running> {
	const dir = ledfxDir();
	assertOnlyDummies(config);
	const port = wanted ?? (await freePort());
	const securePort = await freePort();
	const work = mkdtempSync(join(tmpdir(), 'ledfx-ui-'));
	cpSync(config, join(work, 'config.json'));
	if (certificate) cpSync(certificate, join(work, 'ssl'), { recursive: true });
	const logFile = join(work, 'stdout.log');
	const addressFile = join(work, 'address');
	const log = openSync(logFile, 'w');
	const child = spawn(
		ledfxPython(),
		[
			'-m',
			'ledfx',
			'--offline',
			'--no-tray',
			'--host',
			'127.0.0.1',
			'-p',
			String(port),
			'--port_secure',
			String(securePort),
			'-c',
			work
		],
		{
			cwd: work,
			stdio: ['ignore', log, log],
			env: {
				...process.env,
				// No sound input: LedFx would open the microphone of whoever runs this.
				PULSE_SERVER: 'unix:/nonexistent',
				ALSA_CONFIG_PATH: '/dev/null',
				PYTHONPATH: dir,
				LEDFX_WEB_PAGE: page,
				LEDFX_HTTP_ADDRESS_FILE: addressFile,
				...(languages && { LEDFX_TRANSLATIONS: languages })
			}
		}
	);
	const exited = new Promise((done) => child.once('exit', done));
	const stop = async () => {
		child.kill('SIGTERM');
		const killer = setTimeout(() => child.kill('SIGKILL'), 8000);
		await exited;
		clearTimeout(killer);
		rmSync(work, { recursive: true, force: true });
	};
	const url = `http://127.0.0.1:${port}`;
	const deadline = Date.now() + 60_000;
	for (;;) {
		if (child.exitCode !== null || Date.now() > deadline) {
			const output = readFileSync(logFile, 'utf8').slice(-4000);
			await stop();
			// Somebody else took the port that was free a moment ago.
			if (!wanted && output.includes(`Something is running on port ${port}`))
				return startLedfx({ config, page, languages, certificate });
			throw new Error(`LedFx did not start:\n${output}`);
		}
		// Only the LedFx that has the port writes the file: another one may answer there.
		const up =
			existsSync(addressFile) &&
			(await fetch(`${url}/api/v2/system`).then(
				(r) => r.ok,
				() => false
			));
		if (up && (!certificate || (await listens(securePort)))) break;
		await new Promise((done) => setTimeout(done, 200));
	}
	return {
		url,
		secureUrl: `https://127.0.0.1:${securePort}`,
		port,
		configDir: work,
		stop,
		kill: () => child.kill('SIGKILL')
	};
}

/**
 * A websocket of LedFx, once it is open.
 * @param url of LedFx
 */
export async function openSocket(url: string, path: string) {
	const socket = new WebSocket(url.replace('http', 'ws') + path);
	socket.binaryType = 'arraybuffer';
	await new Promise<void>((done, fail) => {
		socket.onopen = () => done();
		socket.onerror = fail;
	});
	return socket;
}

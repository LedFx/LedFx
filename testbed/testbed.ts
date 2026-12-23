// Starts, tests and stops the test bed. See README.md.
import { execFileSync, spawnSync } from 'node:child_process';
import { existsSync, realpathSync } from 'node:fs';
import { createServer } from 'node:net';
import { join, resolve } from 'node:path';
import { ACCOUNT } from './setup/accounts.ts';
import { setUpHomeAssistant } from './setup/home-assistant.ts';
import { MusicAssistant } from './setup/music-assistant.ts';

const HERE = import.meta.dirname;
const PROJECT = 'ledfx-testbed';

/** What each port of 127.0.0.1 leads to. The same as in door/nginx.conf and compose.yaml. */
export const PORTS = {
	LedFx: 18888,
	'Pixel wall': 18080,
	'Home Assistant': 18123,
	'QLC+': 19999,
	'Music Assistant': 18095
};

export interface Found {
	ledfxDir: string;
	isCheckout: boolean;
	portsTaken: number[];
}

/** What to do before it can start, a sentence for each. */
export function problems({ ledfxDir, isCheckout, portsTaken }: Found): string[] {
	const found: string[] = [];
	if (!isCheckout) found.push(`${ledfxDir} is not a LedFx checkout: set LEDFX_DIR to one.`);
	for (const port of portsTaken) {
		found.push(`Something else uses port ${port} on this machine: stop it first.`);
	}
	return found;
}

function isFree(port: number): Promise<boolean> {
	return new Promise((done) => {
		const server = createServer();
		server.once('error', () => done(false));
		server.listen(port, '127.0.0.1', () => server.close(() => done(true)));
	});
}

/** Runs Docker Compose for this project only. */
function compose(args: string[], { quiet = false } = {}): string {
	const { status, stdout, error } = spawnSync(
		'docker',
		['compose', '--project-name', PROJECT, '--file', join(HERE, 'compose.yaml'), ...args],
		{
			// Compose wants the variable for every command, also to stop.
			env: { LEDFX_DIR: HERE, ...process.env },
			stdio: ['inherit', quiet ? 'pipe' : 'inherit', 'inherit'],
			encoding: 'utf8'
		}
	);
	if (error) console.error(`Docker didn't start: ${error.message}`);
	if (status !== 0) process.exit(status ?? 1);
	return stdout ?? '';
}

const isUp = () => compose(['ps', '--quiet', 'door'], { quiet: true }).trim() !== '';

async function up(profiles: string[]): Promise<void> {
	const ledfxDir = resolve(process.env.LEDFX_DIR ?? join(HERE, '..'));
	const portsTaken: number[] = [];
	if (!isUp()) {
		for (const port of Object.values(PORTS)) if (!(await isFree(port))) portsTaken.push(port);
	}
	const found = problems({
		ledfxDir,
		isCheckout: existsSync(join(ledfxDir, 'ledfx/__main__.py')),
		portsTaken
	});
	if (found.length > 0) {
		console.error(found.join('\n'));
		process.exit(1);
	}
	process.env.LEDFX_DIR = realpathSync(ledfxDir);
	if (!existsSync(join(ledfxDir, 'ledfx/web/index.html'))) {
		console.log('The web page is not built, so the tests that go through it are skipped.');
		console.log('To build it: npm ci && npm run build, in ui/.');
	}
	const chosen = profiles.flatMap((name) => ['--profile', name]);
	compose([...chosen, '--profile', 'packages', 'build']);
	compose(['run', '--rm', 'ledfx-packages']);
	compose(['run', '--rm', 'music']);
	// Afresh, and without what an earlier run had on top.
	down();
	compose([...chosen, 'up', '--detach', '--wait']);
	await Promise.all([
		setUpHomeAssistant(`http://localhost:${PORTS['Home Assistant']}`),
		new MusicAssistant(`http://localhost:${PORTS['Music Assistant']}`).setUp()
	]);
	for (const [name, port] of Object.entries(PORTS))
		console.log(`${name}: http://localhost:${port}`);
	console.log(`Where it asks: user "${ACCOUNT.username}", password "${ACCOUNT.password}"`);
}

function test(args: string[]): void {
	if (!isUp()) {
		console.error('The test bed is not running: start it with "up" first.');
		process.exit(1);
	}
	const { status } = spawnSync(
		'npx',
		['playwright', 'test', '--config', join(HERE, 'e2e/playwright.config.ts'), ...args],
		{ stdio: 'inherit', cwd: HERE }
	);
	process.exit(status ?? 1);
}

/** Everything goes but what was downloaded and built. */
const down = (...options: string[]) =>
	compose(['--profile', '*', 'down', '--remove-orphans', ...options]);

/** Compose's own "--rmi local" leaves images that have a name, as these do. */
function removeBuiltImages() {
	const list = ['image', 'ls', '--quiet', '--filter', 'reference=ledfx-testbed/*'];
	const ids = execFileSync('docker', list, { encoding: 'utf8' }).split('\n').filter(Boolean);
	if (ids.length === 0) return;
	execFileSync('docker', ['image', 'rm', '--force', ...new Set(ids)], { stdio: 'inherit' });
}

const USAGE = `node testbed.ts <command>
  up [profile…]   starts the core, and what the profiles add
  test [args…]    runs the tests, with Playwright's own arguments
  logs [service]  shows what the services write
  down [--all]    stops everything; --all also removes what was built and installed for it`;

if (import.meta.main) {
	const [command, ...args] = process.argv.slice(2);
	if (command === 'up') await up(args);
	else if (command === 'test') test(args);
	else if (command === 'logs') compose(['logs', ...args]);
	else if (command === 'down') {
		const isAll = args.includes('--all');
		down(...(isAll ? ['--volumes'] : []));
		if (isAll) removeBuiltImages();
	} else {
		console.error(USAGE);
		process.exit(1);
	}
}

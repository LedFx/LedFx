// The wall's page, and its answers for tests. This is no part of LedFx, nor of its web page: it is what
// somebody could do to the lights by hand, such as pulling a plug or pressing a button, and what they
// see on them. LedFx must not know about it.
import { readFileSync } from 'node:fs';
import { createServer, type Server, type ServerResponse } from 'node:http';
import { join } from 'node:path';
import type { Lights } from './lights.ts';
import type { Bridge } from './protocols/hue.ts';
import type { WledDevice } from './wled-device.ts';

/** What may wait for someone who records but reads too slowly, in bytes. */
const MOST_WAITING = 50_000_000;

/**
 * GET /lights: every light. GET /lights/<name>: one, with its colours. DELETE /lights: forgets them all.
 *
 * GET /frames, or /frames/<name> for one light: every whole picture from now on, as a line of JSON
 * each, until whoever asked hangs up. "rgb" is base64, three bytes a pixel.
 *
 * PUT /wled/off: the WLED's web server refuses everyone, while its pixels still work. PUT /wled/on: it
 * is back. PUT /pixels/off: the other way round, and it forgets what it showed. PUT /pixels/on. Each
 * says when it was done, as "atMs".
 *
 * PUT /hue/locked: the Hue bridge pairs only after its button was pressed. PUT /hue/press: somebody
 * presses it. PUT /hue/forget: it knows nobody any more. PUT /hue/open: everyone can pair again.
 *
 * GET /requests: what the WLED's web server was asked, and when.
 *
 * "?at=<address>" after these is for the WLED at that address. Without it they are for every WLED.
 */
export function serveWall(
	lights: Lights,
	wleds: WledDevice[],
	port: number,
	bridge?: Bridge
): Server {
	const toBridge = new Map<string | undefined, (bridge: Bridge) => void>([
		['locked', (bridge) => bridge.setLocked(true)],
		['open', (bridge) => bridge.setLocked(false)],
		['press', (bridge) => bridge.press()],
		['forget', (bridge) => bridge.forget()]
	]);
	return createServer((request, response) => {
		const json = (value: unknown, status = 200) => {
			response.writeHead(status, { 'content-type': 'application/json' });
			response.end(JSON.stringify(value));
		};
		let first, name, at: string | null;
		try {
			const { pathname, searchParams } = new URL(request.url ?? '/', 'http://wall');
			[, first, name] = pathname.split('/').map(decodeURIComponent);
			at = searchParams.get('at');
		} catch {
			return json({ error: 'This is no address.' }, 400);
		}
		const asked = `${request.method} /${first}`;
		const command = toBridge.get(name);
		const chosen = wleds.filter((wled) => at === null || wled.at === at);
		const turn = async (what: (wled: WledDevice) => Promise<number>) => {
			if (chosen.length === 0) json({ error: 'There is no WLED at this address.' }, 404);
			else json({ atMs: Math.max(...(await Promise.all(chosen.map(what)))) });
		};
		if (asked === 'GET /') {
			response.writeHead(200, { 'content-type': 'text/html; charset=utf-8' });
			response.end(readFileSync(join(import.meta.dirname, 'page.html')));
		} else if (asked === 'DELETE /lights') {
			lights.clear();
			json({});
		} else if (asked === 'GET /lights' && name === undefined) {
			json(lights.list());
		} else if (asked === 'GET /lights') {
			const light = lights.list().find((each) => each.name === name);
			if (light) json({ ...light, rgb: lights.colours(name!) });
			else json({ error: 'Nothing came for this light.' }, 404);
		} else if (asked === 'GET /frames') {
			record(lights, name, response);
		} else if (asked === 'PUT /wled' && (name === 'on' || name === 'off')) {
			void turn((wled) => wled.setWeb(name === 'on'));
		} else if (asked === 'PUT /pixels' && (name === 'on' || name === 'off')) {
			void turn((wled) => wled.setPixels(name === 'on'));
		} else if (asked === 'PUT /hue' && bridge && command) {
			command(bridge);
			json({});
		} else if (asked === 'GET /requests') {
			json(chosen.flatMap(({ at, requests }) => requests.map((each) => ({ at, ...each }))));
		} else {
			json({ error: 'There is nothing here.' }, 404);
		}
	}).listen(port);
}

function record(lights: Lights, name: string | undefined, response: ServerResponse): void {
	response.writeHead(200, { 'content-type': 'application/x-ndjson' });
	response.flushHeaders(); // they say that it has begun
	const stop = lights.watch(({ light, atMs, rgb }) => {
		if (name !== undefined && light !== name) return;
		response.write(
			`${JSON.stringify({ light, atMs, rgb: Buffer.from(rgb).toString('base64') })}\n`
		);
		if (response.writableLength > MOST_WAITING) response.destroy();
	});
	response.on('close', stop);
}

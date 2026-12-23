// Records a small picture of every effect in LedFx, for the effect picker, and a film of each ready-made
// one that people can start their own from: npm run effects:pictures
//
// An isolated LedFx runs each effect on dummy lights to a made-up beat, and what it renders is the
// picture: one moment of a matrix effect, or two seconds of a strip, from top to bottom. An effect
// that stays dark (it needs a file, a text or another light) gets none, and the picker shows its name.
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { crc32, deflateSync } from 'node:zlib';
import {
	BINARY_KINDS,
	BINARY_LAYOUTS,
	type ClientMessages
} from '../src/lib/api/generated/live-messages.ts';
import type { components } from '../src/lib/api/generated/v2';
import { FILM } from '../src/lib/effects/film-sizes.ts';
import { json, openSocket, startLedfx } from './ledfx.ts';
import { chooseInput, playBeat } from './sound.ts';

type Effect = components['schemas']['EffectSchema'];
type Recipe = components['schemas']['EffectRecipe'];
type Virtual = components['schemas']['Virtual'];

const LAYOUT = BINARY_LAYOUTS.PreviewFrame;
const WIDTH = 64;
const HEIGHT = 32;
const COLUMNS = 8;
const LANES = 4;
const WARM_UP_MS = 1500;
const RECORD_MS = 4000;
const FPS = 30;
const out = resolve(import.meta.dirname, '../src/lib/effects');

// Each lane has a strip and a matrix, so that several effects can be recorded at once.
const lanes = Array.from({ length: LANES }, (_, i) => ({
	strip: `Strip ${i}`,
	matrix: `Matrix ${i}`
}));
// The ids in the file are only for its own references: LedFx gives its own.
const light = (name: string, pixels: number, rows: number) => ({
	device: { id: name, type: 'dummy', config: { name, pixel_count: pixels } },
	virtual: {
		id: name,
		is_device: name,
		auto_generated: false,
		config: { name, rows },
		segments: [[name, 0, pixels - 1, false]],
		effects: {}
	}
});
const FILMED = 'For films';
const { columns, rows } = FILM.matrix;
const lights = [
	...lanes.flatMap(({ strip, matrix }) => [
		light(strip, WIDTH, 1),
		light(matrix, WIDTH * HEIGHT, HEIGHT)
	]),
	light(FILMED, columns * rows, rows)
];
const work = mkdtempSync(join(tmpdir(), 'ledfx-pictures-'));
const config = join(work, 'config.json');
writeFileSync(
	config,
	JSON.stringify({
		schema_version: 5,
		scan_on_startup: false,
		sendspin_always_on: false,
		integrations: [],
		devices: lights.map(({ device }) => device),
		virtuals: lights.map(({ virtual }) => virtual)
	})
);

const ledfx = await startLedfx({ config });
try {
	const socket = await connect();
	const beat = await playBeat(ledfx.url, 'effect-pictures');
	await wait(200);
	await chooseInput(ledfx.url, 'effect-pictures');
	const virtuals = await json<Virtual[]>(await fetch(`${ledfx.url}/api/v2/virtuals`));
	const idOf = (name: string) => {
		const found = virtuals.find((each) => each.config.name === name);
		if (!found) throw new Error(`LedFx has no light "${name}"`);
		return found.id;
	};
	const effects = await json<Effect[]>(await fetch(`${ledfx.url}/api/v2/schemas/effect`));
	const queue = effects.sort((a, b) => a.type.localeCompare(b.type));
	const pictures: { id: string; picture: Buffer }[] = [];
	const dark: string[] = [];
	await Promise.all(
		lanes.map(async (lane) => {
			for (let effect = queue.shift(); effect; effect = queue.shift()) {
				const isMatrix = effect.uses_rows;
				const picture = await record(
					socket,
					idOf(lane[isMatrix ? 'matrix' : 'strip']),
					effect.type,
					isMatrix
				);
				if (picture) pictures.push({ id: effect.type, picture });
				else dark.push(effect.type);
			}
		})
	);
	const films = join(out, 'films');
	rmSync(films, { recursive: true, force: true });
	mkdirSync(films, { recursive: true });
	const recipes = await json<Recipe[]>(await fetch(`${ledfx.url}/api/v2/effect-recipes`));
	for (const { id, name, definition, suits } of recipes) {
		const size = FILM[suits === 'matrix' ? 'matrix' : 'strip'];
		const saved = await fetch(`${ledfx.url}/api/v2/effects`, {
			method: 'POST',
			headers: { 'content-type': 'application/json' },
			body: JSON.stringify({ name, definition })
		});
		const { id: type } = await json<{ id: string }>(saved);
		const on = idOf(size.rows === 1 ? lanes[0]!.strip : FILMED);
		const frames = await watch(socket, on, type, (FILM.seconds + 1) * 1000);
		const whole = frames.filter((frame) => frame.length === size.columns * size.rows * 3);
		const every = Math.round((FPS * FILM.seconds) / size.frames);
		const film = whole.filter((_, i) => i % every === 0).slice(0, size.frames);
		if (film.length < size.frames) throw new Error(`Only ${film.length} frames of ${name}`);
		const picture = png(Buffer.concat(film), size.columns, size.rows * size.frames);
		writeFileSync(join(films, `${id}.png`), picture);
	}
	socket.close();
	beat.stop();
	if (!pictures.length)
		throw new Error('Every effect was dark: something is wrong with the recording.');
	pictures.sort((a, b) => a.id.localeCompare(b.id));
	mkdirSync(out, { recursive: true });
	writeFileSync(join(out, 'pictures.png'), sheet(pictures.map(({ picture }) => picture)));
	writeFileSync(
		join(out, 'pictures.json'),
		JSON.stringify({ columns: COLUMNS, effects: pictures.map(({ id }) => id) }, null, '\t') + '\n'
	);
	console.log(`${pictures.length} pictures. Dark: ${dark.sort().join(', ')}`);
} finally {
	await ledfx.stop();
	rmSync(work, { recursive: true, force: true });
}

async function connect() {
	const socket = await openSocket(ledfx.url, '/api/v2/websocket');
	const send = (message: ClientMessages['subscribe_virtual_preview' | 'close']) =>
		socket.send(JSON.stringify(message));
	const listeners = new Map<number, (rgb: Buffer) => void>();
	socket.onmessage = ({ data }: MessageEvent<string | ArrayBuffer>) => {
		if (typeof data === 'string') return;
		const frame = new DataView(data);
		if (frame.getUint8(LAYOUT.kind) !== BINARY_KINDS.PreviewFrame) return;
		const id = frame.getUint32(LAYOUT.id, true);
		listeners.get(id)?.(Buffer.from(data, LAYOUT.data));
	};
	let nextId = 1;
	return {
		close: () => socket.close(),
		watch(light: string, listener: (rgb: Buffer) => void) {
			const id = nextId++;
			listeners.set(id, listener);
			send({ id, type: 'subscribe_virtual_preview', virtual_id: light, fps: FPS });
			return () => {
				listeners.delete(id);
				send({ id, type: 'close' });
			};
		}
	};
}

type Socket = Awaited<ReturnType<typeof connect>>;

/** What a light shows of an effect once that has settled. Nothing when it can't run it. */
async function watch(socket: Socket, light: string, type: string, ms: number): Promise<Buffer[]> {
	const answer = await fetch(`${ledfx.url}/api/v2/virtuals/${light}/effect`, {
		method: 'PUT',
		headers: { 'content-type': 'application/json' },
		body: JSON.stringify({ type })
	});
	if (!answer.ok) return [];
	await wait(WARM_UP_MS);
	const frames: Buffer[] = [];
	const stop = socket.watch(light, (rgb) => frames.push(rgb));
	await wait(ms);
	stop();
	return frames;
}

async function record(socket: Socket, light: string, type: string, isMatrix: boolean) {
	const frames = await watch(socket, light, type, RECORD_MS);
	const size = WIDTH * (isMatrix ? HEIGHT : 1) * 3;
	const whole = frames.filter((frame) => frame.length === size);
	const candidates = isMatrix ? whole : windows(whole);
	const best = candidates
		.map((rgb) => ({ rgb, score: interest(rgb) }))
		.sort((a, b) => b.score - a.score)[0];
	return best && best.score > 0 ? best.rgb : null;
}

/** Every second frame of a strip as a row: each picture that can be made of them. */
function windows(frames: Buffer[]) {
	const rows = frames.filter((_, i) => i % 2 === 0);
	return rows
		.slice(0, Math.max(0, rows.length - HEIGHT + 1))
		.map((_, i) => Buffer.concat(rows.slice(i, i + HEIGHT)));
}

/** How much there is to see: the share that is lit, times the number of colours. 0 when dark. */
function interest(rgb: Buffer) {
	const colors = new Set();
	let lit = 0;
	for (let i = 0; i < rgb.length; i += 3) {
		const [red = 0, green = 0, blue = 0] = rgb.subarray(i, i + 3);
		if (Math.max(red, green, blue) < 40) continue;
		lit++;
		colors.add((red >> 5) * 64 + (green >> 5) * 8 + (blue >> 5));
	}
	const share = lit / (rgb.length / 3);
	return share < 0.01 ? 0 : Math.min(share, 0.6) * Math.log2(1 + colors.size);
}

/** All pictures in one PNG, row by row. */
function sheet(pictures: Buffer[]) {
	const rows = Math.ceil(pictures.length / COLUMNS);
	const stride = COLUMNS * WIDTH * 3;
	const rgb = Buffer.alloc(stride * rows * HEIGHT);
	pictures.forEach((picture, n) => {
		for (let y = 0; y < HEIGHT; y++) {
			const to = (Math.floor(n / COLUMNS) * HEIGHT + y) * stride + (n % COLUMNS) * WIDTH * 3;
			picture.copy(rgb, to, y * WIDTH * 3, (y + 1) * WIDTH * 3);
		}
	});
	return png(rgb, COLUMNS * WIDTH, rows * HEIGHT);
}

function png(rgb: Buffer, width: number, height: number) {
	const raw = Buffer.alloc((width * 3 + 1) * height); // each row starts with its filter: none
	for (let i = 0; i < rgb.length; i++) {
		// Fewer shades make a much smaller file, and nobody sees it at this size.
		raw[i + Math.floor(i / (width * 3)) + 1] = rgb[i]! & 0xf8;
	}
	const chunk = (type: string, data: Buffer) => {
		const body = Buffer.concat([Buffer.from(type), data]);
		const ends = Buffer.alloc(8);
		ends.writeUInt32BE(data.length, 0);
		ends.writeUInt32BE(crc32(body), 4);
		return Buffer.concat([ends.subarray(0, 4), body, ends.subarray(4)]);
	};
	const header = Buffer.alloc(13);
	header.writeUInt32BE(width, 0);
	header.writeUInt32BE(height, 4);
	header.set([8, 2], 8); // 8 bits, RGB
	return Buffer.concat([
		Buffer.from('\x89PNG\r\n\x1a\n', 'latin1'),
		chunk('IHDR', header),
		chunk('IDAT', deflateSync(raw, { level: 9 })),
		chunk('IEND', Buffer.alloc(0))
	]);
}

function wait(ms: number) {
	return new Promise((done) => setTimeout(done, ms));
}

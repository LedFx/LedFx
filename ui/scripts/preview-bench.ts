// Measures what live previews cost the browser: npm run bench:previews
//
// The app and its LedFx are real. The frames are made up, and come over a websocket of their own as
// LedFx would send them, at sizes and a rate that LedFx itself doesn't reach. There is no GPU here,
// so putting the page together costs more than on a real screen.
import { chromium } from '@playwright/test';
import { createServer } from 'node:http';
import { WebSocketServer } from 'ws';
import {
	BINARY_KINDS,
	BINARY_LAYOUTS,
	type ClientMessages
} from '../src/lib/api/generated/live-messages.ts';
import type { components } from '../src/lib/api/generated/v2';
import { startLedfx } from './ledfx.ts';
import { listen } from './services.ts';

/** What the page tells the server of pictures, in its address. */
type Wanted = Record<'id' | 'rows' | 'columns' | 'max_pixels', string>;

interface Seen {
	came: number;
	bytes: number;
	drawn: number;
	worst: number;
	last: WeakMap<HTMLCanvasElement, number>;
}

declare global {
	interface Window {
		seen: Seen;
	}
}

const LAYOUT = BINARY_LAYOUTS.PreviewFrame;
const RATE = Number(process.env.RATE ?? 120);
const SECONDS = 4;
const ONE_LIGHT = '/#/lights/vrt_c5n8t1wv4z';
const CASES = [
	{ name: '16×16', path: ONE_LIGHT, rows: 16, columns: 16 },
	{ name: '256×256 (66k)', path: ONE_LIGHT, rows: 256, columns: 256 },
	{ name: '512×512 (262k)', path: ONE_LIGHT, rows: 512, columns: 512 },
	{ name: 'strip of 65k', path: ONE_LIGHT, rows: 1, columns: 65_535 },
	{ name: 'all lights, 256×256 each', path: '/#/', rows: 256, columns: 256 }
];

/** A light of this size as LedFx sends it to somebody who can show max_pixels. */
function fit(rows: number, columns: number, max_pixels: number): [number, number] {
	const scale = Math.min(1, Math.sqrt(max_pixels / (rows * columns)));
	if (rows * scale < 1) return [1, Math.min(columns, max_pixels)];
	return [Math.floor(rows * scale), Math.floor(columns * scale)];
}

/** A few different pictures, as websocket messages of LedFx. */
function messages({ id, ...light }: Wanted) {
	const [rows, columns] = fit(+light.rows, +light.columns, +light.max_pixels);
	return Array.from({ length: 6 }, (_, picture) => {
		const rgb = Buffer.alloc(rows * columns * 3, 0).map((_, i) => (i * 7 + picture * 40) % 256);
		const header = Buffer.alloc(LAYOUT.data);
		header.writeUInt8(BINARY_KINDS.PreviewFrame, LAYOUT.kind);
		header.writeUInt16LE(rows, LAYOUT.rows);
		header.writeUInt16LE(columns, LAYOUT.columns);
		header.writeUInt32LE(Number(id), LAYOUT.id);
		return Buffer.concat([header, rgb]);
	});
}

/** Sends the pictures that a page asks for. Like LedFx, it leaves out what a slow page can't take. */
async function startPictures() {
	const server = createServer();
	new WebSocketServer({ server }).on('connection', (socket, request) => {
		socket.on('error', () => {});
		const query = new URL(request.url ?? '', 'http://x').searchParams;
		const [id = '', rows = '', columns = '', max_pixels = ''] = [
			'id',
			'rows',
			'columns',
			'max_pixels'
		].map((key) => query.get(key) ?? '');
		const ready = messages({ id, rows, columns, max_pixels });
		const start = performance.now();
		let last = 0;
		const timer = setInterval(() => {
			const due = Math.floor(((performance.now() - start) / 1000) * RATE);
			const frame = ready[due % ready.length];
			if (!frame || due === last || socket.bufferedAmount > 0) return;
			last = due;
			socket.send(frame);
		}, 1);
		socket.on('close', () => clearInterval(timer));
	});
	return listen(server);
}

/** Runs in the page: gets previews from the other server, and counts what is drawn. */
function redirectPreviews({ port, rows, columns }: Record<'port' | 'rows' | 'columns', number>) {
	const seen: Seen = { came: 0, bytes: 0, drawn: 0, worst: 0, last: new WeakMap() };
	window.seen = seen;
	const Real = window.WebSocket;
	window.WebSocket = class extends Real {
		#pictures = new Map<number, WebSocket>();
		override send(text: string) {
			const message: ClientMessages['subscribe_virtual_preview' | 'close'] = JSON.parse(text);
			if (message.type === 'close') this.#pictures.get(message.id)?.close();
			if (message.type !== 'subscribe_virtual_preview') return super.send(text);
			const { id, max_pixels } = message;
			const query = new URLSearchParams(
				Object.entries({ id, rows, columns, max_pixels }).map(([key, value]) => [key, `${value}`])
			);
			const pictures = new Real(`ws://127.0.0.1:${port}/?${query}`);
			pictures.binaryType = 'arraybuffer';
			pictures.onmessage = (event: MessageEvent<ArrayBuffer>) => {
				seen.came++;
				seen.bytes += event.data.byteLength;
				this.onmessage?.(event);
			};
			this.#pictures.set(id, pictures);
		}
	};
	// The app draws with this form of the two only.
	const { prototype } = CanvasRenderingContext2D;
	const putImageData: (
		this: CanvasRenderingContext2D,
		image: ImageData,
		x: number,
		y: number
	) => void = prototype.putImageData;
	CanvasRenderingContext2D.prototype.putImageData = function (
		this: CanvasRenderingContext2D,
		image: ImageData,
		x: number,
		y: number
	) {
		putImageData.call(this, image, x, y);
		if (this.canvas.dataset.testid !== 'preview') return;
		const now = performance.now();
		seen.drawn++;
		seen.worst = Math.max(seen.worst, now - (seen.last.get(this.canvas) ?? now));
		seen.last.set(this.canvas, now);
	};
}

const pictures = await startPictures();
const ledfx = await startLedfx({ frontendParent: 'dist' });
const browser = await chromium.launch({ args: ['--disable-frame-rate-limit'] });
try {
	const table = [];
	for (const { name, path, rows, columns } of CASES) {
		const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
		const errors: string[] = [];
		page.on('pageerror', (error) => errors.push(error.message));
		await page.addInitScript(redirectPreviews, { port: pictures.port, rows, columns });
		// The page asks for as much as it can show of a light of this shape.
		await page.route('**/api/v2/virtuals', async (route) => {
			const response = await route.fetch();
			const virtuals: components['schemas']['Virtual'][] = await response.json();
			for (const light of virtuals) {
				light.config.rows = rows;
				light.pixel_count = rows * columns;
			}
			await route.fulfill({ response, json: virtuals });
		});
		await page.goto(ledfx.url + path);
		await page.getByTestId('preview').first().waitFor({ state: 'attached' });
		await page.waitForTimeout(3000);
		const client = await page.context().newCDPSession(page);
		await client.send('Performance.enable');
		const read = async () => {
			const { metrics } = await client.send('Performance.getMetrics');
			const of = (key: string) => metrics.find((each) => each.name === key)?.value ?? NaN;
			return { script: of('ScriptDuration'), busy: of('TaskDuration'), at: of('Timestamp') };
		};
		await page.evaluate(() =>
			Object.assign(window.seen, { came: 0, bytes: 0, drawn: 0, worst: 0 })
		);
		const before = await read();
		await page.waitForTimeout(SECONDS * 1000);
		const after = await read();
		const { came, bytes, drawn, worst } = await page.evaluate(() => window.seen);
		const seconds = after.at - before.at;
		table.push({
			lights: name,
			'came/s': Math.round(came / seconds),
			'KB each': Math.round(bytes / came / 1000),
			'drawn/s': Math.round(drawn / seconds),
			'script ms/drawn': +(((after.script - before.script) * 1000) / drawn).toFixed(2),
			'main thread %': Math.round(((after.busy - before.busy) / seconds) * 100),
			'longest gap ms': Math.round(worst),
			errors: errors.length
		});
		await page.close();
	}
	console.table(table);
} finally {
	await browser.close();
	await ledfx.stop();
	pictures.stop();
}

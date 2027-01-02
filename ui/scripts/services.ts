// Stand-ins for what integrations connect to, for tests: a broker and a QLC+ that write down what
// they get. On loopback only.
import { Aedes } from 'aedes';
import { createSocket } from 'node:dgram';
import { createServer as createHttpServer, type IncomingMessage, request } from 'node:http';
import { createServer, type Server, type Socket } from 'node:net';
import { WebSocketServer } from 'ws';

export async function listen(server: Server) {
	await new Promise<void>((done) => server.listen(0, '127.0.0.1', done));
	const address = server.address();
	if (!address || typeof address === 'string') throw new Error('The server has no port.');
	const sockets = new Set<Socket>();
	server.on('connection', (socket) => {
		sockets.add(socket);
		socket.on('error', () => {});
	});
	return {
		port: address.port,
		stop() {
			for (const socket of sockets) socket.destroy();
			server.close();
		}
	};
}

/** An MQTT broker that lets in whoever sends this password. */
export async function startBroker(password: string) {
	/** What clients published, in the order it came. */
	const topics: string[] = [];
	const broker = await Aedes.createBroker({
		// Refused without an error of our own, a client is told it is not authorised.
		authenticate: (_client, _user, sent, done) => done(null, sent?.toString() === password)
	});
	// Without a client it is one of the broker's own messages.
	broker.on('publish', ({ topic }, client) => {
		if (client) topics.push(topic);
	});
	const { port, stop } = await listen(createServer(broker.handle));
	return {
		port,
		topics,
		stop() {
			stop();
			broker.close();
		}
	};
}

/** QLC+'s own numbers for its kinds of widgets. */
export const WIDGET = { BUTTON: 1, SLIDER: 2, FRAME: 4 } as const;

/** QLC+'s own numbers for what a button does: on until pressed again, or only while it is held. */
export const ACTION = { TOGGLE: 0, FLASH: 1 } as const;

export const { BUTTON, SLIDER } = WIDGET;
export const { FLASH } = ACTION;

interface Widget {
	id: number;
	typeId: typeof WIDGET.BUTTON | typeof WIDGET.SLIDER;
	caption: string;
	/** Of a button. */
	actionType?: (typeof ACTION)[keyof typeof ACTION];
}

/** QLC+ 5 with these widgets in its virtual console: this much of what version 5.3.1 answers. */
export async function startQlc(widgets: Widget[]) {
	/** "widget|value", in the order they came. */
	const received: string[] = [];
	const server = createHttpServer((request, response) => {
		if (request.url !== '/vc.json') return void response.writeHead(404).end();
		response.setHeader('content-type', 'application/json');
		const page = { typeId: WIDGET.FRAME, id: -2, caption: 'Page 1', children: widgets };
		response.end(JSON.stringify({ pages: [page] }));
	});
	// "ws" answers pings by itself, without which LedFx takes the connection for dead.
	new WebSocketServer({ server }).on('connection', (socket) => {
		socket.on('error', () => {});
		socket.on('message', (data) => received.push(data.toString()));
	});
	return { ...(await listen(server)), received };
}

/**
 * A proxy that shows a server in a folder of its own, as Home Assistant does with its apps.
 * @param target the server's address
 * @param folder such as "/ingress/abc"
 * @param instead what it answers itself, by the path
 */
export async function startProxy(
	target: string,
	folder: string,
	instead: (path: string) => { headers: Record<string, string>; body: string } | undefined = () =>
		undefined
) {
	const forward = ({ method, url, headers }: IncomingMessage) =>
		url?.startsWith(`${folder}/`) &&
		request(target + url.slice(folder.length), { method, headers }).on('error', () => {});
	const server = createHttpServer((incoming, response) => {
		const own = instead(incoming.url ?? '');
		if (own) return void response.writeHead(200, own.headers).end(own.body);
		const outgoing = forward(incoming);
		if (!outgoing) return void response.writeHead(404).end();
		outgoing.on('response', (answer) => {
			response.writeHead(answer.statusCode ?? 500, answer.headers);
			answer.pipe(response);
		});
		incoming.pipe(outgoing);
	});
	server.on('upgrade', (incoming, socket) => {
		const outgoing = forward(incoming);
		if (!outgoing) return void socket.destroy();
		outgoing.on('upgrade', ({ rawHeaders }, upstream) => {
			const lines = rawHeaders.map((text, i) => text + (i % 2 ? '\r\n' : ': ')).join('');
			socket.write(`HTTP/1.1 101 Switching Protocols\r\n${lines}\r\n`);
			upstream
				.on('error', () => socket.destroy())
				.pipe(socket)
				.pipe(upstream);
		});
		outgoing.end();
	});
	const { port, stop } = await listen(server);
	return { url: `http://127.0.0.1:${port}${folder}/`, stop };
}

const ARTNET_PORT = 6454;

/**
 * Where an ArtDmx packet has its fields, in bytes from its start. From "ArtDmx packet definition" in
 * https://art-net.org.uk/downloads/art-net.pdf. The opcode is sent low byte first, the other numbers of
 * two bytes high byte first, and the universe low byte (SubUni) before high (Net).
 */
const ART_DMX = {
	id: 0,
	opCode: 8,
	protocolVersion: 10,
	sequence: 12, // 0: packets aren't numbered
	physical: 13,
	universe: 14,
	length: 16,
	data: 18
} as const;
const ART_DMX_OPCODE = 0x5000;
const ART_NET_VERSION = 14;

/**
 * A lighting desk that sends one universe over Art-Net to this computer, as often as a real one.
 */
export function startDesk(universe: number) {
	const channels = 16;
	const packet = Buffer.alloc(ART_DMX.data + channels);
	packet.write('Art-Net\0', ART_DMX.id);
	packet.writeUInt16LE(ART_DMX_OPCODE, ART_DMX.opCode);
	packet.writeUInt16BE(ART_NET_VERSION, ART_DMX.protocolVersion);
	packet.writeUInt16LE(universe, ART_DMX.universe);
	packet.writeUInt16BE(channels, ART_DMX.length);
	const socket = createSocket('udp4');
	const timer = setInterval(() => socket.send(packet, ARTNET_PORT, '127.0.0.1'), 40);
	return {
		/** @param channel from 1 */
		set(channel: number, value: number) {
			packet[ART_DMX.data + channel - 1] = value;
		},
		stop() {
			clearInterval(timer);
			socket.close();
		}
	};
}

/** What sends OSC over UDP: a phone with TouchOSC, say. A number goes as a float, as most send it. */
export function startOscSender(port: number) {
	const socket = createSocket('udp4');
	/** Ends with a zero, and fills up to four bytes. */
	const text = (value: string) => {
		const bytes = Buffer.from(value);
		return Buffer.concat([bytes, Buffer.alloc(4 - (bytes.length % 4))]);
	};
	const float = (value: number) => {
		const bytes = Buffer.alloc(4);
		bytes.writeFloatBE(value);
		return bytes;
	};
	const send = (address: string, ...values: (string | number)[]) => {
		const types = values.map((value) => (typeof value === 'string' ? 's' : 'f')).join('');
		const all = values.map((value) => (typeof value === 'string' ? text(value) : float(value)));
		socket.send(Buffer.concat([text(address), text(`,${types}`), ...all]), port, '127.0.0.1');
	};
	let beat = 0;
	const clock = setInterval(() => send('/clock', beat++), 200);
	return {
		send,
		stop() {
			clearInterval(clock);
			socket.close();
		}
	};
}

/**
 * A Nanoleaf with three panels, as https://forum.nanoleaf.me/docs describes its Open API. It lets
 * somebody in only for a while after its power button was held.
 * host: an address on loopback.
 */
export async function startNanoleaf(host: string) {
	const PORT = 16_021;
	const TOKEN = 'given-by-the-stand-in';
	let isOpen = false;
	let isStreaming = false;
	const positionData = [0, 1, 2].map((i) => ({ panelId: 11 + i, x: i * 100, y: 0, o: 0 }));
	const info = {
		name: 'Canvas ADF9',
		serialNo: 'S19124C0001',
		manufacturer: 'Nanoleaf',
		firmwareVersion: '9.2.4',
		model: 'NL29',
		state: { on: { value: true } },
		panelLayout: { layout: { numPanels: 3, sideLength: 100, positionData } }
	};
	const server = createHttpServer((incoming, response) => {
		incoming.resume();
		const reply = (status: number, json?: unknown) => {
			response.writeHead(status, { 'content-type': 'application/json' });
			response.end(json === undefined ? undefined : JSON.stringify(json));
		};
		const path = incoming.url!.replace(/\/$/, '');
		if (path === '/api/v1/new') return isOpen ? reply(200, { auth_token: TOKEN }) : reply(403);
		const [, what] = path.split(`/api/v1/${TOKEN}`);
		if (what === undefined) return reply(401);
		if (incoming.method === 'PUT') {
			isStreaming ||= what === '/effects';
			return reply(204);
		}
		if (what === '') return reply(200, info);
		if (what === '/state/on') return reply(200, info.state.on);
		if (what === '/effects/select') return reply(200, isStreaming ? '*ExtControl*' : '*Solid*');
		reply(404);
	});
	await new Promise<void>((done) => server.listen(PORT, host, done));
	return {
		port: PORT,
		name: info.name,
		holdButton: () => (isOpen = true),
		stop() {
			server.closeAllConnections();
			server.close();
		}
	};
}

/** What WLED's AudioReactive calls these in its settings. */
export const SYNC = { OFF: 0, SEND: 1, RECEIVE: 2 } as const;

/**
 * Some effects of WLED 0.15.0 with what it says of them (wled00/FX.cpp), as the documentation above
 * explains it: 2 needs a matrix, v follows the volume, f the frequencies. RSVD and - are numbers without one.
 */
const WLED_EFFECTS = [
	['Solid', ''],
	['RSVD', ''],
	['-', ''],
	['Aurora', '!,!;;!;1;sx=24,pal=50'],
	['Rainbow', '!,Size;;!'],
	['Gravimeter', 'Rate of fall,Sensitivity;!,!;!;1v;ix=128,m12=2,si=0'],
	['Freqwave', 'Speed,Sound effect,Low bin,High bin,Pre-amp;;;01f;m12=2,si=0'],
	['GEQ', 'Fade speed,Ripple decay,# of bands,,,Color bars;!,,Peaks;!;2f;c1=255,c2=255,pal=11,si=0']
] as const;

/** Fills in the page of usermods: a WLED where nobody has chosen any pins. */
const PINS_SCRIPT = ['SDA', 'SCL', 'MOSI', 'MISO', 'SCLK']
	.map((pin) => `d.Sf.${pin}.value=-1;`)
	.join('');

/**
 * What WLED makes of that page's fields. They are called usermod:setting or usermod:group:setting,
 * and the first of a name says its type.
 */
function usermodsOf(form: URLSearchParams) {
	const usermods: Record<string, Record<string, unknown>> = {};
	for (const [field, text] of form) {
		const [usermod, ...path] = field.split(':');
		const name = path.pop();
		if (!usermod || name === undefined) continue;
		let place = (usermods[usermod] ??= {});
		for (const group of path) place = (place[group] ??= {}) as Record<string, unknown>;
		const before = place[name];
		if (before === undefined) place[name] = text === 'false' ? false : text;
		else if (typeof before === 'boolean') place[name] = true;
		else place[name] = before === 'number' ? Number(text) : text;
	}
	return usermods;
}

/**
 * A WLED, as https://kno.wled.ge/interfaces/json-api describes it, with the settings of its AudioReactive.
 * Its page of usermods is as in WLED's own source (wled00/xml.cpp and set.cpp of 0.15.0).
 * At the port that a WLED has, so only in a network of its own: see isolated.sh.
 * host: an address on loopback.
 */
export async function startWled(host: string, name: string) {
	const mac = host
		.split('.')
		.map(Number)
		.concat(0, 0)
		.map((part) => part.toString(16).padStart(2, '0'));
	const settings = {
		id: { name },
		hw: { led: { total: 30, fps: 42 } },
		light: { gc: { bri: 1, col: 2.8 } },
		um: { AudioReactive: { enabled: true, sync: { port: 11_988, mode: SYNC.OFF as number } } }
	};
	let startedAt = Date.now() - 3_600_000;
	let isAway = false;
	let staysAway = false;
	let isLocked = false;
	let gammaAfter: number | undefined;
	let matrix: { w: number; h: number } | undefined;
	let losesAnswer = false;
	const info = () => ({
		ver: '0.15.0',
		vid: 2_412_100,
		leds: {
			count: 30,
			pwr: 0,
			fps: 0,
			maxpwr: 850,
			maxseg: 32,
			rgbw: false,
			wv: false,
			cct: false,
			...(matrix && { matrix })
		},
		name,
		udpport: 21_324,
		live: false,
		lm: '',
		lip: '',
		uptime: Math.floor((Date.now() - startedAt) / 1000),
		brand: 'WLED',
		product: 'FOSS',
		mac: mac.join(''),
		ip: host
	});
	const segment = (id: number, n?: string) => ({
		id,
		start: id * 15,
		stop: (id + 1) * 15,
		on: true,
		fx: 0,
		...(n && { n })
	});
	const state = {
		on: true,
		bri: 128,
		transition: 7,
		ps: -1,
		pl: -1,
		lor: 0,
		mainseg: 0,
		seg: [segment(0, 'Left edge'), segment(1)]
	};
	const names = () => WLED_EFFECTS.map(([name]) => name);
	const answers: Record<string, () => unknown> = {
		'/json': () => ({ state, info: info(), effects: names(), palettes: ['Default'] }),
		'/json/info': info,
		'/json/state': () => state,
		'/json/eff': names,
		'/json/effects': names,
		'/json/fxdata': () => WLED_EFFECTS.map(([, data]) => data),
		'/json/cfg': () => settings
	};
	const restart = () => {
		isAway = true;
		const start = () => {
			if (staysAway) return void setTimeout(start, 50);
			isAway = false;
			startedAt = Date.now();
			settings.light.gc.col = gammaAfter ?? settings.light.gc.col;
		};
		setTimeout(start, 500);
	};
	const server = createHttpServer(async (incoming, response) => {
		if (isAway) return void incoming.socket.destroy();
		const path = incoming.url!.split('?')[0]!.replace(/(.)\/$/, '$1');
		const reply = (status: number, json: unknown) => {
			response.writeHead(status, { 'content-type': 'application/json' });
			response.end(JSON.stringify(json));
		};
		if (path.startsWith('/settings') && isLocked) return reply(401, 'PIN incorrect.');
		if (incoming.method === 'GET') {
			if (path === '/settings/s.js') {
				response.writeHead(200, { 'content-type': 'application/javascript' });
				return void response.end(`function GetV(){var d=document;${PINS_SCRIPT}}`);
			}
			return path in answers ? reply(200, answers[path]!()) : reply(404, { error: 4 });
		}
		const chunks: Buffer[] = [];
		for await (const chunk of incoming) chunks.push(chunk as Buffer);
		const sent = Buffer.concat(chunks).toString();
		if (path === '/settings/um') {
			const form = new URLSearchParams(sent);
			settings.um = usermodsOf(form) as typeof settings.um;
			reply(200, 'Usermods settings saved.');
			if (form.has('RBT')) restart();
			return;
		}
		if (losesAnswer) incoming.socket.destroy();
		else reply(200, { success: true });
		losesAnswer = false;
		const { rb, seg = [] } = JSON.parse(sent);
		for (const change of [seg].flat()) {
			const changed = state.seg.find(({ id }) => id === change.id);
			if (!changed || change.fx === undefined) continue;
			changed.fx = change.fx;
			state.pl = -1; // a playlist ends once somebody chooses
		}
		if (rb === true) restart();
	});
	await new Promise<void>((done) => server.listen(80, host, done));
	return {
		sync: () => settings.um.AudioReactive.sync,
		/** What each segment shows. */
		effects: () => state.seg.map(({ fx }) => names()[fx]),
		runPlaylist: () => (state.pl = 1),
		/** Its first segment is a matrix of 5 x 3, and the other a strip beside it. */
		addMatrix() {
			matrix = { w: 5, h: 3 };
			Object.assign(state.seg[0]!, { start: 0, stop: 5, startY: 0, stopY: 3 });
			Object.assign(state.seg[1]!, { startY: 0, stopY: 1 });
		},
		/** It does the next thing that it is asked for, and its answer doesn't arrive. */
		loseAnswer: () => (losesAnswer = true),
		/** With a PIN, as nobody has entered it. */
		lock: (locked: boolean) => (isLocked = locked),
		/** Once it restarts, for as long as this is true. */
		stayAway: (stays: boolean) => (staysAway = stays),
		/** It has this for the gamma of its colors when it starts again. */
		startWithGamma: (gamma: number) => (gammaAfter = gamma),
		stop() {
			staysAway = false; // or it would wait for ever, after a test that failed
			server.closeAllConnections();
			server.close();
		}
	};
}

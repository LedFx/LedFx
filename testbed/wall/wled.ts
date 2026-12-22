// A WLED as others see it: https://kno.wled.ge/interfaces/json-api/ and its mDNS service. What
// /json/cfg takes is in deserializeConfig: https://github.com/wled/WLED/blob/main/wled00/cfg.cpp What it says
// of a matrix is in serializeInfo and serializeSegment: https://github.com/wled/WLED/blob/main/wled00/json.cpp
// Its pixels come over DDP, UDP or sACN, which wled-device.ts receives.
import { hostname } from 'node:os';
import multicastDns from 'multicast-dns';
import type { Answer, Asked } from './json-server.ts';
import { OWN_ADDRESS } from './network.ts';

const SERVICE = '_wled._tcp.local';

/** How one WLED is told from another. */
export interface Identity {
	name: string;
	mac: string;
	host: string;
	ip: string;
}

/** number: from 1 on. */
export const identityOf = (number: number, ip = OWN_ADDRESS): Identity => ({
	name: number === 1 ? 'Wall WLED' : `Wall WLED ${number}`,
	mac: `02c0ffee${number.toString(16).padStart(4, '0')}`,
	host: number === 1 ? hostname() : `${hostname()}-${number}`,
	ip
});

/** A part of a matrix: where its corner is, and its size. */
interface Panel {
	x?: number;
	y?: number;
	w?: number;
	h?: number;
}

/** All panels together. Undefined: they are no matrix, as each side has to be longer than 1. */
function sizeOf(panels: Panel[]): { w: number; h: number } | undefined {
	const w = Math.max(1, ...panels.map((panel) => (panel.x ?? 0) + (panel.w ?? 8)));
	const h = Math.max(1, ...panels.map((panel) => (panel.y ?? 0) + (panel.h ?? 8)));
	return w > 1 && h > 1 ? { w, h } : undefined;
}

export function wledApi({ name, mac, host, ip }: Identity): (asked: Asked) => Answer {
	const state = { on: true, bri: 128 };
	let count = 100;
	let panels: Panel[] = [];
	const segment = () => {
		const matrix = sizeOf(panels);
		const stop = matrix?.w ?? count;
		return {
			...{ id: 0, start: 0, stop, ...(matrix && { startY: 0, stopY: matrix.h }), len: stop },
			...{ grp: 1, spc: 0, on: true, bri: 255 }
		};
	};
	const leds = () => ({
		...{ count, rgbw: false, wv: 0, cct: 0 },
		...{ pwr: 0, fps: 0, maxpwr: 0, maxseg: 32 },
		matrix: sizeOf(panels) // JSON leaves out what is undefined, as WLED does for a strip
	});
	const answers: Record<string, () => unknown> = {
		'/json/info': () => ({
			ver: '0.15.3',
			vid: 2508020,
			leds: { ...leds(), seglc: [1], lc: 1 },
			str: false,
			name,
			udpport: 21324,
			live: false,
			lm: '',
			lip: '',
			ws: 0,
			fxcount: 187,
			palcount: 71,
			wifi: { bssid: '02:C0:FF:EE:00:00', rssi: -50, signal: 100, channel: 1 },
			fs: { u: 12, t: 983, pmt: 0 },
			ndc: 0,
			arch: 'esp32',
			core: 'v3.3.6',
			freeheap: 180000,
			uptime: Math.round(process.uptime()),
			opt: 79,
			brand: 'WLED',
			product: 'FOSS',
			mac,
			ip
		}),
		'/json/state': () => ({
			...state,
			transition: 7,
			ps: -1,
			pl: -1,
			mainseg: 0,
			seg: [segment()]
		}),
		'/json/nodes': () => ({ nodes: [] }),
		'/json/cfg': () => ({
			id: { mdns: host, name },
			hw: {
				led: {
					total: count,
					matrix: panels.length > 0 ? { mpc: panels.length, panels } : undefined,
					ins: [{ start: 0, len: count }]
				}
			},
			if: { live: { en: true, port: 5568, timeout: 25, dmx: { uni: 1, addr: 1, mode: 4 } } }
		})
	};
	answers['/json'] = () => ({ state: answers['/json/state']!(), info: answers['/json/info']!() });

	return ({ method, path, body }) => {
		const answer = answers[path];
		if (method === 'POST') {
			if (!body) return { status: 400, body: { error: 9 } }; // WLED's own, to JSON it can't read
			if (path === '/json/cfg') {
				// As its LED settings do: how many are on each output.
				const outputs: { len: number }[] = body.hw?.led?.ins ?? [];
				if (outputs.length > 0) count = outputs.reduce((sum, { len }) => sum + len, 0);
				// And its 2D settings. "mpc" is how many panels count.
				const { mpc = 1, panels: given = [] } = body.hw?.led?.matrix ?? {};
				if (given.length > 0) panels = given.slice(0, mpc);
				return { body: { success: true } };
			}
			if (body.on !== undefined) state.on = body.on === 't' ? !state.on : body.on;
			if (body.bri !== undefined) state.bri = body.bri;
			if (!body.v) return { body: { success: true } };
		}
		return answer ? { body: answer() } : { status: 404, body: { error: 4 } };
	};
}

export function announceWled({ name, mac, host, ip }: Identity): void {
	const target = `${host}.local`;
	const instance = `${name}.${SERVICE}`;
	const records = [
		{ name: SERVICE, type: 'PTR' as const, ttl: 120, data: instance },
		{ name: instance, type: 'SRV' as const, ttl: 120, data: { target, port: 80 } },
		{ name: instance, type: 'TXT' as const, ttl: 120, data: [`mac=${mac}`] },
		{ name: target, type: 'A' as const, ttl: 120, data: ip }
	];
	// Bound to its own address, it would get no multicast.
	const mdns = multicastDns({ interface: OWN_ADDRESS, bind: '0.0.0.0' });
	mdns.on('query', ({ questions }) => {
		const isAsked = questions.some(({ name, type }) =>
			records.some(
				(record) =>
					record.name.toLowerCase() === name.toLowerCase() &&
					((type as string) === 'ANY' || type === record.type)
			)
		);
		if (isAsked) mdns.respond(records);
	});
}

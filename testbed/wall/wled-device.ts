// A whole WLED on the wall: its web server, and its ports for pixels. Each can be turned off.
import { once } from 'node:events';
import { type Answer, type Asked, serveJson } from './json-server.ts';
import { type Lights, monotonicMs } from './lights.ts';
import { receive } from './network.ts';
import * as ddp from './protocols/ddp.ts';
import * as sacn from './protocols/sacn.ts';
import * as wledUdp from './protocols/wled-udp.ts';
import { type Identity, wledApi } from './wled.ts';

const HTTP_PORT = 80;
const PORTS = { http: HTTP_PORT, ddp: ddp.PORT, wledUdp: wledUdp.PORT, sacn: sacn.PORT };
/** The last ones that are kept. */
const MOST_REQUESTS = 1000;

/** What someone asked a WLED's web server. */
export interface Request {
	/** On the clock of monotonicMs. */
	atMs: number;
	method: string;
	path: string;
}

export interface WledDevice {
	/** Undefined: every address of this machine. */
	at: string | undefined;
	requests: Request[];
	/** Off: its web server refuses everyone. Gives when that was done, on the clock of monotonicMs. */
	setWeb(on: boolean): Promise<number>;
	/** Off: its ports for pixels are closed, and it forgets what it showed. */
	setPixels(on: boolean): Promise<number>;
}

/**
 * at: its address, if it is not the only one. Its lights are then called "ddp@<address>" and so on.
 * others: answers first, for a device that wants the same port.
 */
export function wledDevice(
	lights: Lights,
	identity: Identity,
	at?: string,
	others: (asked: Asked) => Answer | undefined = () => undefined,
	ports = PORTS
): WledDevice {
	const requests: Request[] = [];
	const answer = wledApi(identity);
	const web = serveJson(
		ports.http,
		(asked) => {
			requests.push({ atMs: monotonicMs(), method: asked.method, path: asked.path });
			if (requests.length > MOST_REQUESTS) requests.shift();
			return others(asked) ?? answer(asked);
		},
		{ at }
	);

	const named = (protocol: string) => (at ? `${protocol}@${at}` : protocol);
	const names = { ddp: named('ddp'), wledUdp: named('wled-udp'), sacn: named('sacn') };
	const groups = at ? [] : [1, 2, 3, 4, sacn.SYNC_UNIVERSE].map(sacn.groupOf);
	const pixels = [
		receive(ports.ddp, (packet) => ddp.ddp(lights, packet, names.ddp), { at }),
		receive(ports.wledUdp, (packet) => wledUdp.wledUdp(lights, packet, names.wledUdp), { at }),
		receive(ports.sacn, sacn.sacn(lights, names.sacn), { at, groups })
	];

	return {
		at,
		requests,
		async setWeb(on) {
			if (on && !web.listening) await once(web.listen(ports.http, at), 'listening');
			else if (!on && web.listening) {
				const closed = once(web, 'close');
				web.close();
				web.closeAllConnections();
				await closed;
			}
			return monotonicMs();
		},
		async setPixels(on) {
			if (on) await Promise.all(pixels.map((port) => port.open()));
			else {
				for (const port of pixels) port.close();
				for (const name of Object.values(names)) lights.forget(name);
			}
			return monotonicMs();
		}
	};
}

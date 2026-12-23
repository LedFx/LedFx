// Streaming ACN, ANSI E1.31: https://tsp.esta.org/tsp/documents/docs/ANSI_E1-31-2018.pdf
// Checked against another implementation: https://github.com/Hundemeier/sacn
import type { Lights } from '../lights.ts';
import { newPictures, showUniverse } from './dmx.ts';

export const PORT = 5568;

const ACN = Buffer.from('ASC-E1.17\0\0\0');
const DATA = 126;
/** The root layer's kinds of packet. */
const CARRIES_DATA = 4;
const EXTENDED = 8;
/** An extended packet of 49 bytes. The other kind lists what a source sends. */
const SYNC = 1;
/** Which most senders use to sync. A real receiver joins the one it reads in the data. */
export const SYNC_UNIVERSE = 63999;

/** Where a universe is sent to when it isn't sent to one address. */
export const groupOf = (universe: number) => `239.255.${universe >> 8}.${universe & 0xff}`;

export function sacn(lights: Lights, name = 'sacn'): (packet: Buffer) => void {
	/** By the universe of the sync that it waits for: data by universe. */
	const waiting = new Map<number, Map<number, Buffer>>();

	const isNew = newPictures();

	const takeData = (packet: Buffer) => {
		if (packet.length < DATA || packet.readUInt32BE(40) !== 2) return lights.malformed(name);
		const universe = packet.readUInt16BE(113);
		/** With the start code, which isn't a channel. */
		const values = packet.readUInt16BE(123);
		const data = packet.subarray(DATA, DATA + values - 1);
		if (universe < 1 || data.length !== values - 1) return lights.malformed(name);
		if (packet[125] !== 0) return;
		const sync = packet.readUInt16BE(109);
		if (sync === 0) {
			showUniverse(lights, name, universe - 1, data);
			if (isNew(universe)) lights.done(name);
			return;
		}
		waiting.set(sync, (waiting.get(sync) ?? new Map<number, Buffer>()).set(universe, data));
	};

	const takeExtended = (packet: Buffer) => {
		if (packet.length < 49) return lights.malformed(name);
		if (packet.readUInt32BE(40) !== SYNC) return;
		const sync = packet.readUInt16BE(45);
		const picture = waiting.get(sync);
		if (!picture) return;
		for (const [universe, data] of picture) showUniverse(lights, name, universe - 1, data);
		lights.done(name);
		waiting.delete(sync);
	};

	return (packet) => {
		const isAcn =
			packet.length >= 44 &&
			packet.readUInt16BE(0) === 0x0010 &&
			packet.subarray(4, 16).equals(ACN);
		const kind = isAcn ? packet.readUInt32BE(18) : undefined;
		if (kind === CARRIES_DATA) takeData(packet);
		else if (kind === EXTENDED) takeExtended(packet);
		else lights.malformed(name);
	};
}

// Art-Net 4: https://art-net.org.uk/downloads/art-net.pdf
import type { Lights } from '../lights.ts';
import { newPictures, showUniverse } from './dmx.ts';

export const PORT = 6454;
const NAME = 'artnet';

const ID = Buffer.from('Art-Net\0');
const OP_DMX = 0x5000;
const DATA = 18;

export function artnet(lights: Lights): (packet: Buffer) => void {
	const isNew = newPictures();
	return (packet) => {
		if (packet.length < 10 || !packet.subarray(0, 8).equals(ID)) return lights.malformed(NAME);
		if (packet.readUInt16LE(8) !== OP_DMX) return; // such as a poll
		if (packet.length < DATA) return lights.malformed(NAME);
		const universe = packet.readUInt16LE(14);
		const data = packet.subarray(DATA, DATA + packet.readUInt16BE(16));
		if (data.length !== packet.readUInt16BE(16)) return lights.malformed(NAME);
		showUniverse(lights, NAME, universe, data);
		if (isNew(universe)) lights.done(NAME);
	};
}

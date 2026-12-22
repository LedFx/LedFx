// Distributed Display Protocol: http://www.3waylabs.com/ddp/
import { type Lights, withoutWhite } from '../lights.ts';

export const PORT = 4048;

const VERSION = 0b1100_0000;
const VERSION_1 = 0b0100_0000;
const TIMECODE = 0b0001_0000;
const NOT_PIXELS = 0b0000_1110; // storage, reply, query
const PUSH = 0b0000_0001;
/** What the channels are, and then 3 for eight bits each: red, green and blue, and those with a white. */
const UNSAID = 0;
const RGB = 0b0000_1011;
const RGBW = 0b0001_1011;
/** The display itself, and all there are. Others are for its settings. */
const DISPLAYS = [1, 255];

export function ddp(lights: Lights, packet: Buffer, name = 'ddp'): void {
	const flags = packet[0] ?? 0;
	const header = flags & TIMECODE ? 14 : 10;
	if (packet.length < header || (flags & VERSION) !== VERSION_1) return lights.malformed(name);
	if (flags & NOT_PIXELS || !DISPLAYS.includes(packet[3]!)) return;
	const offset = packet.readUInt32BE(4);
	const data = packet.subarray(header, header + packet.readUInt16BE(8));
	const channels = packet[2] === RGBW ? 4 : 3;
	const isKnown = [UNSAID, RGB, RGBW].includes(packet[2]!) || data.length === 0;
	const isWhole = data.length === packet.readUInt16BE(8);
	if (!isKnown || !isWhole || data.length % channels || offset % channels) {
		return lights.malformed(name);
	}
	if (data.length > 0) {
		lights.show(name, offset / channels, channels === 4 ? withoutWhite(data) : data);
	}
	if (flags & PUSH) lights.done(name);
}

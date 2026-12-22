// Open Pixel Control: http://openpixelcontrol.org/. That says "typically over TCP", and the servers of
// openpixelcontrol and Fadecandy take nothing else. LedFx only has UDP.
import { type Lights } from '../lights.ts';

export const PORT = 7890;
const NAME = 'opc';
const SET_COLOURS = 0;

export function opc(lights: Lights, packet: Buffer): void {
	const [, command] = packet;
	if (packet.length < 4 || packet.readUInt16BE(2) !== packet.length - 4) {
		return lights.malformed(NAME);
	}
	if (command !== SET_COLOURS) return;
	const colours = packet.subarray(4);
	lights.show(NAME, 0, colours.subarray(0, colours.length - (colours.length % 3)));
	lights.done(NAME);
}

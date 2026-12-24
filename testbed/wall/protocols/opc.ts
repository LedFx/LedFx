// Open Pixel Control: http://openpixelcontrol.org/. That says "typically over TCP", and the servers of
// openpixelcontrol and Fadecandy take nothing else. LedFx has UDP too.
import { type Lights } from '../lights.ts';
import { pictures } from '../stream.ts';

export const PORT = 7890;
const NAME = 'opc';
const SET_COLOURS = 0;
/** Channel, command, and in two bytes how much follows. */
const HEAD = 4;

export function opc(lights: Lights, packet: Buffer): void {
	const [, command] = packet;
	if (packet.length < HEAD || packet.readUInt16BE(2) !== packet.length - HEAD) {
		return lights.malformed(NAME);
	}
	if (command !== SET_COLOURS) return;
	const colours = packet.subarray(HEAD);
	lights.show(NAME, 0, colours.subarray(0, colours.length - (colours.length % 3)));
	lights.done(NAME);
}

/** One connection over TCP, where nothing but the head says where a message ends. */
export const opcStream = (lights: Lights) =>
	pictures(
		'',
		(bytes) => (bytes.length < HEAD ? undefined : HEAD + bytes.readUInt16BE(2)),
		(packet) => opc(lights, packet)
	);

// Adalight, over a serial port: https://github.com/adafruit/Adalight. What LedFx writes to the port
// in its container comes here as packets.
import { type Lights } from '../lights.ts';
import { pictures } from '../stream.ts';

export const PORT = 7891;
const NAME = 'adalight';
const START = 'Ada';
/** "Ada", the number of the last LED, and a check. */
const HEADER = 6;

const isHeader = (bytes: Buffer) => (bytes[3]! ^ bytes[4]! ^ 0x55) === bytes[5];

export function adalight(lights: Lights): (bytes: Buffer) => void {
	return pictures(
		START,
		(bytes) => {
			if (bytes.length < HEADER) return undefined;
			// Its length can't be trusted: the search goes on right after its start.
			if (!isHeader(bytes)) return START.length;
			return HEADER + (bytes.readUInt16BE(3) + 1) * 3;
		},
		(picture) => {
			if (picture.length < HEADER) return lights.malformed(NAME);
			lights.show(NAME, 0, picture.subarray(HEADER));
			lights.done(NAME);
		}
	);
}

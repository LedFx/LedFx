// Adalight, over a serial port: https://github.com/adafruit/Adalight. What LedFx writes to the port
// in its container comes here as packets.
import { type Lights } from '../lights.ts';
import { pictures } from '../stream.ts';

export const PORT = 7891;
const NAME = 'adalight';
/** "Ada", the number of the last LED, and a check. */
const HEADER = 6;

export function adalight(lights: Lights): (bytes: Buffer) => void {
	return pictures(
		'Ada',
		(bytes) => (bytes.length < HEADER ? undefined : HEADER + (bytes.readUInt16BE(3) + 1) * 3),
		(picture) => {
			if ((picture[3]! ^ picture[4]! ^ 0x55) !== picture[5]) return lights.malformed(NAME);
			lights.show(NAME, 0, picture.subarray(HEADER));
			lights.done(NAME);
		}
	);
}

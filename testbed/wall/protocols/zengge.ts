// Bulbs of Zengge, also sold as MagicHome. There is no published description. Others found it out:
// https://github.com/jangxx/node-magichome and https://github.com/lightinglibs/flux_led
import { type Lights } from '../lights.ts';

export const PORT = 5577;
const NAME = 'zengge';
const ON = 0x23;
/** Without the whites. */
const MODEL = 0x33;

const withSum = (...bytes: number[]) =>
	Buffer.from([...bytes, bytes.reduce((sum, byte) => sum + byte, 0) & 0xff]);

/** One conversation with a bulb: takes what comes, and gives the answers. */
export function zengge(lights: Lights): (bytes: Buffer) => Buffer[] {
	let waiting = Buffer.alloc(0);
	let power = ON;
	let colour: number[] = [0, 0, 0];

	const answer = (command: Buffer): Buffer | undefined => {
		switch (command[0]) {
			case 0x81:
				return withSum(0x81, MODEL, power, 0x61, 0, 0x10, ...colour, 0, 3, 0, 0);
			case 0x71:
				power = command[1]!;
				if (power !== ON) lights.show(NAME, 0, Uint8Array.of(0, 0, 0));
				return withSum(0x0f, 0x71, power);
		}
		colour = [...command.subarray(1, 4)];
		lights.show(NAME, 0, Uint8Array.from(colour));
		lights.done(NAME);
		return undefined;
	};

	return (bytes) => {
		const answers: Buffer[] = [];
		waiting = Buffer.concat([waiting, bytes]);
		while (waiting.length > 0) {
			const length = { 0x81: 4, 0x71: 4, 0x31: 8, 0x41: 8 }[waiting[0]!];
			if (length === undefined) {
				waiting = Buffer.alloc(0); // for older bulbs, which this one isn't
				break;
			}
			if (waiting.length < length) break;
			const command = waiting.subarray(0, length);
			waiting = waiting.subarray(length);
			if (!withSum(...command.subarray(0, -1)).equals(command)) lights.malformed(NAME);
			else answers.push(...[answer(command)].filter((each) => each !== undefined));
		}
		return answers;
	};
}

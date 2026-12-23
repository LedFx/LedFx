// Open Sound Control: https://opensoundcontrol.stanford.edu/spec-1_0.html
// That says nothing about lights. QLC+ sends them as /universe/dmx/channel with a value from 0 to 1:
// https://docs.qlcplus.org/v4/plugins/osc. The ways to put more in one message are LedFx's own.
import { type Lights } from '../lights.ts';
import { newPictures } from './dmx.ts';

export const PORT = 9000;
const NAME = 'osc';

export function osc(lights: Lights): (packet: Buffer) => void {
	const isNew = newPictures();
	return (packet) => {
		let at = 0;
		/** Ends in one to four zeros, so that the next part starts at a multiple of four. */
		const text = () => {
			const end = packet.indexOf(0, at);
			const value = packet.toString('latin1', at, end < 0 ? undefined : end);
			at = end < 0 ? packet.length + 1 : (Math.floor(end / 4) + 1) * 4;
			return value;
		};
		const number = /(\d+)$/.exec(text())?.[1];
		const count = text().match(/f/g)?.length ?? 0;
		if (number === undefined || count === 0 || at + count * 4 !== packet.length) {
			return lights.malformed(NAME);
		}
		const values = Uint8Array.from({ length: count }, (_, i) =>
			Math.round(packet.readFloatBE(at + i * 4) * 255)
		);
		// One value is one channel at that number. More are whole pixels.
		lights.showChannels(NAME, Number(number) * (count === 1 ? 1 : 3), values);
		if (isNew(Number(number))) lights.done(NAME);
	};
}

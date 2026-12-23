// Govee's lights: https://app-h5.govee.com/user-manual/wlan-guide (the LAN API). Its "razer" command,
// which sets each part, isn't in there. Others found it out, and agree on it:
// https://github.com/bochelork/govee_razer_led/blob/main/PROTOCOL.md
// https://github.com/andyed/suffuse/blob/main/references/lan-razer.md
import { type Lights } from '../lights.ts';

export const PORT = 4003;
/** A light answers to this one, wherever the question came from. */
export const REPLY_PORT = 4002;
const NAME = 'govee';
const START = 0xbb;
const COLOURS = 0xb0;
const ENABLE = 0xb1;

/** Gives the answer to a packet, if there is one. */
export function govee(lights: Lights): (packet: Buffer) => string | undefined {
	/** Until then it shows its own effects, and no colours that are sent. */
	let enabled = false;

	/** Start, length (2), command, what the length counts, and all bytes so far as one XOR. */
	const razer = (bytes: Buffer) => {
		const sum = bytes.reduce((all, byte) => all ^ byte, 0);
		if (bytes.length < 6 || bytes[0] !== START || sum !== 0) return lights.malformed(NAME);
		const data = bytes.subarray(4, -1);
		if (bytes.readUInt16BE(1) !== data.length) return lights.malformed(NAME);
		if (bytes[3] === ENABLE) enabled = data[0] === 1;
		if (bytes[3] !== COLOURS || !enabled) return;
		const [, count = 0] = data; // after whether they flow into each other
		if (data.length !== 2 + count * 3) return lights.malformed(NAME);
		lights.show(NAME, 0, data.subarray(2));
		lights.done(NAME);
	};

	return (packet) => {
		let command: { cmd?: string; data?: { pt?: unknown } } | undefined;
		try {
			command = JSON.parse(packet.toString()).msg;
		} catch {
			return void lights.malformed(NAME);
		}
		if (command?.cmd === 'razer') {
			const pt = command.data?.pt;
			razer(Buffer.from(typeof pt === 'string' ? pt : '', 'base64'));
		}
		if (command?.cmd !== 'devStatus') return undefined;
		const color = { r: 255, g: 255, b: 255 };
		const data = { onOff: 1, brightness: 100, color, colorTemInKelvin: 0 };
		return JSON.stringify({ msg: { cmd: 'devStatus', data } });
	};
}

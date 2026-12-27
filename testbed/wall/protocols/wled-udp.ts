// WLED's UDP realtime: https://kno.wled.ge/interfaces/udp-realtime/
import { type Lights, withoutWhite } from '../lights.ts';

export const PORT = 21324;

/** The most that WLED on an ESP32 gets of a packet: parsePacket() in NetworkUdp.cpp of arduino-esp32. */
const MOST_BYTES = 1460;

/** The pixels it gets, from a byte on. The last one is lost if only a part of it came. */
function received(packet: Buffer, from: number, size: number): Buffer {
	const pixels = Math.floor((Math.min(packet.length, MOST_BYTES) - from) / size);
	return packet.subarray(from, from + pixels * size);
}

export function wledUdp(lights: Lights, packet: Buffer, name = 'wled-udp'): void {
	if (packet.length < 2) return lights.malformed(name);
	const length = packet.length - 2; // after the kind and the seconds until WLED goes back
	switch (packet[0]) {
		case 1: {
			// WARLS: which pixel, and its color
			if (length % 4) return lights.malformed(name);
			const body = received(packet, 2, 4);
			for (let i = 0; i < body.length; i += 4) {
				lights.show(name, body[i]!, body.subarray(i + 1, i + 4));
			}
			break;
		}
		case 2: // DRGB
			if (length % 3) return lights.malformed(name);
			lights.show(name, 0, received(packet, 2, 3));
			break;
		case 3: // DRGBW
			if (length % 4) return lights.malformed(name);
			lights.show(name, 0, withoutWhite(received(packet, 2, 4)));
			break;
		case 4: {
			// DNRGB: from a pixel on
			if (length < 2 || (length - 2) % 3) return lights.malformed(name);
			const first = packet.readUInt16BE(2);
			lights.show(name, first, received(packet, 4, 3));
			if (first > 0) return;
			break;
		}
		case 0: // WLED telling others what it does
			return;
		default:
			return lights.malformed(name);
	}
	lights.done(name);
}

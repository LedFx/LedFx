// WLED's UDP realtime: https://kno.wled.ge/interfaces/udp-realtime/
import { type Lights, withoutWhite } from '../lights.ts';

export const PORT = 21324;

export function wledUdp(lights: Lights, packet: Buffer, name = 'wled-udp'): void {
	if (packet.length < 2) return lights.malformed(name);
	const body = packet.subarray(2); // after the kind and the seconds until WLED goes back
	switch (packet[0]) {
		case 1: // WARLS: which pixel, and its colour
			if (body.length % 4) return lights.malformed(name);
			for (let i = 0; i < body.length; i += 4) {
				lights.show(name, body[i]!, body.subarray(i + 1, i + 4));
			}
			break;
		case 2: // DRGB
			if (body.length % 3) return lights.malformed(name);
			lights.show(name, 0, body);
			break;
		case 3: // DRGBW
			if (body.length % 4) return lights.malformed(name);
			lights.show(name, 0, withoutWhite(body));
			break;
		case 4: // DNRGB: from a pixel on
			if (body.length < 2 || (body.length - 2) % 3) return lights.malformed(name);
			lights.show(name, body.readUInt16BE(0), body.subarray(2));
			if (body.readUInt16BE(0) > 0) return;
			break;
		case 0: // WLED telling others what it does
			return;
		default:
			return lights.malformed(name);
	}
	lights.done(name);
}

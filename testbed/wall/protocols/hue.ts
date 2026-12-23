// A Philips Hue bridge with an entertainment zone:
// https://developers.meethue.com/develop/hue-entertainment/hue-entertainment-api/ (needs an account).
// The same without one: https://iotech.blog/posts/philips-hue-entertainment-api/ and the code of
// https://github.com/music-assistant/hue-entertainment
// Its id, its refusal until somebody presses its button, and what an area says of its lights:
// https://github.com/home-assistant-libs/aiohue. How it announces itself:
// https://github.com/home-assistant/core/tree/dev/homeassistant/components/hue
import { spawn } from 'node:child_process';
import { randomBytes, randomUUID } from 'node:crypto';
import type { Answer, Asked } from '../json-server.ts';
import { type Lights } from '../lights.ts';
import { announce } from '../mdns.ts';
import { OWN_ADDRESS } from '../network.ts';
import { pictures } from '../stream.ts';

const NAME = 'hue';
const ZONE = 'Testbed';
/** Three lamps in a row, each a channel of its own. */
const LAMPS = [-1, 0, 1].map((x) => ({
	position: { x, y: 1, z: 0 },
	light: { rid: randomUUID(), rtype: 'light' },
	service: { rid: randomUUID(), rtype: 'entertainment' }
}));
const CHANNELS = LAMPS.map(({ position, service }, channel_id) => ({
	channel_id,
	position,
	members: [{ service, index: 0 }]
}));
/** Its MAC address with "fffe" in the middle, as a bridge makes it. */
const BRIDGE_ID = '02C0FFFFFEEE0001';
const MODEL = 'BSB002';
/** How long a press of its button counts. */
const PRESSED_MS = 30_000;
/** "HueStream", version (2), a number, two zeros, how colours are given, a zero, and the zone's id (36). */
const HEADER = 52;
const VERSION = 2;
const RGB = 0;

interface Zone {
	id: string;
	status: string;
}

/** Each channel is its number, and red, green and blue of two bytes each. */
export function hueStream(lights: Lights, zone: Zone): (bytes: Buffer) => void {
	return pictures(
		'HueStream',
		() => HEADER + CHANNELS.length * 7,
		(picture) => {
			const id = picture.toString('latin1', 16, HEADER);
			if (picture[9] !== VERSION || picture[14] !== RGB || id !== zone.id) {
				return lights.malformed(NAME);
			}
			if (zone.status !== 'active') return;
			for (let at = HEADER; at < picture.length; at += 7) {
				const [red, , green, , blue] = picture.subarray(at + 1, at + 6);
				lights.show(NAME, picture[at]!, Uint8Array.of(red!, green!, blue!));
			}
			lights.done(NAME);
		}
	);
}

export const pairing = () => ({
	username: randomBytes(20).toString('hex'),
	clientkey: randomBytes(16).toString('hex'),
	applicationId: randomUUID(),
	zoneId: randomUUID()
});

export const announceHue = (): void =>
	announce({
		type: '_hue._tcp.local',
		name: 'Wall Hue',
		host: 'wall-hue',
		ip: OWN_ADDRESS,
		port: 443,
		says: [`bridgeid=${BRIDGE_ID.toLowerCase()}`, `modelid=${MODEL}`]
	});

export interface Bridge {
	answer: (asked: Asked) => Answer | undefined;
	/** Whether somebody has to press its button before it pairs. At first everyone can. */
	setLocked(locked: boolean): void;
	press(): void;
	/** As after a reset: it knows nobody. */
	forget(): void;
}

export function hue(
	lights: Lights,
	{ username: firstUsername, clientkey, applicationId, zoneId }: ReturnType<typeof pairing>
): Bridge {
	let username = firstUsername;
	let isLocked = false;
	let pressedAt = -Infinity;
	let isKnown = true;
	const zone = {
		id: zoneId,
		type: 'entertainment_configuration',
		id_v1: '/groups/200',
		metadata: { name: ZONE },
		name: ZONE,
		status: 'inactive',
		channels: CHANNELS,
		configuration_type: 'music',
		light_services: LAMPS.map(({ light }) => light),
		locations: {
			service_locations: LAMPS.map(({ service, position }) => ({
				service,
				position,
				positions: [position]
			}))
		}
	};
	receiveEncrypted(applicationId, clientkey, hueStream(lights, zone));

	const zones = '/clip/v2/resource/entertainment_configuration';
	const answer = ({ method, path, headers, body }: Asked): Answer | undefined => {
		switch (`${method} ${path}`) {
			case 'POST /api':
				if (isLocked && performance.now() - pressedAt > PRESSED_MS) {
					const error = { type: 101, address: '', description: 'link button not pressed' };
					return { body: [{ error }] };
				}
				isKnown = true;
				return {
					body: [{ success: { username, ...(body?.generateclientkey && { clientkey }) } }]
				};
			case 'GET /api/config':
				return {
					body: {
						name: 'Wall Hue',
						modelid: MODEL,
						bridgeid: BRIDGE_ID,
						swversion: '1965053040'
					}
				};
			case `GET /api/${username}`:
				return { body: {} };
		}
		if (!isKnown || headers['hue-application-key'] !== username) return { status: 403 };
		switch (`${method} ${path}`) {
			case 'GET /auth/v1':
				return { headers: { 'hue-application-id': applicationId }, body: {} };
			case `GET ${zones}`:
			case `GET ${zones}/${zone.id}`:
				return { body: { errors: [], data: [zone] } };
			case `PUT ${zones}/${zone.id}`:
				zone.status = body?.action === 'start' ? 'active' : 'inactive';
				return { body: { errors: [], data: [{ rid: zone.id, rtype: zone.type }] } };
		}
		return undefined;
	};
	return {
		answer,
		setLocked: (locked) => {
			isLocked = locked;
			pressedAt = -Infinity;
		},
		press: () => (pressedAt = performance.now()),
		forget: () => {
			isKnown = false;
			// Who pairs again gets another one. The key stays: OpenSSL has it from the start.
			username = pairing().username;
			zone.status = 'inactive'; // else it still shows what comes
		}
	};
}

/** Node.js can't end DTLS. OpenSSL can: it writes what it decrypts. One sender at a time. */
function receiveEncrypted(identity: string, key: string, take: (bytes: Buffer) => void): void {
	const cipher = 'PSK-AES128-GCM-SHA256';
	const how = ['-dtls1_2', '-nocert', '-cipher', cipher, '-psk_identity', identity, '-psk', key];
	const openssl = spawn('openssl', ['s_server', '-accept', '2100', '-quiet', ...how], {
		stdio: ['pipe', 'pipe', 'inherit']
	});
	openssl.stdout.on('data', take);
	openssl.on('exit', (code) => {
		console.error(`openssl ended with ${code}: nothing comes for the Hue any more`);
	});
}

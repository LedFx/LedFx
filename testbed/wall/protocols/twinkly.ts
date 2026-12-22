// Twinkly's lights: https://xled-docs.readthedocs.io/en/latest/. How the squares say where their LEDs
// are: https://github.com/jtn0123/squares_controller/blob/main/src/twinkly_protocol.py. A power cut
// starts it anew, and so it forgets its login and its mode.
import { randomBytes } from 'node:crypto';
import type { Answer, Asked } from '../json-server.ts';
import { type Lights } from '../lights.ts';

export const PORT = 7777;
export const PATH = '/xled/v1/';
const NAME = 'twinkly';
/** Five squares side by side: more than one packet holds. */
const WIDTH = 40;
const HEIGHT = 8;
/** What one packet holds. */
const PART = 900;

const OK = { code: 1000 };

export function twinkly(lights: Lights) {
	/** The one of the last login, which counts once it is verified. */
	let given = '';
	let token = '';
	/** Only "rt", real time, shows what comes over UDP. */
	let mode = 'movie';
	const startedAt = performance.now();

	/** The third version: a token of eight bytes, two zeros, which part it is, and its colours. */
	const take = (packet: Buffer) => {
		const colours = packet.subarray(12);
		if (packet[0] !== 3 || colours.length === 0 || colours.length % 3) {
			return lights.malformed(NAME);
		}
		if (mode !== 'rt' || packet.toString('base64', 1, 9) !== token) return;
		lights.show(NAME, (packet[11]! * PART) / 3, colours);
		if (colours.length < PART) lights.done(NAME);
	};

	// y counts up from the bottom. Here the first LED is the top left one.
	const coordinates = Array.from({ length: WIDTH * HEIGHT }, (_, i) => ({
		x: ((i % WIDTH) / (WIDTH - 1)) * 2 - 1,
		y: 1 - Math.floor(i / WIDTH) / (HEIGHT - 1),
		z: 0
	}));
	const answer = ({ method, path, headers, body }: Asked): Answer | undefined => {
		const what = `${method} ${path.replace(PATH, '')}`;
		if (what === 'POST login') {
			given = randomBytes(8).toString('base64');
			const rest = { authentication_token_expires_in: 14400, 'challenge-response': '0'.repeat(40) };
			return { body: { ...OK, authentication_token: given, ...rest } };
		}
		if (what === 'GET gestalt') {
			const led = { bytes_per_led: 3, led_profile: 'RGB', number_of_led: coordinates.length };
			// Of the newer lights, which count it in milliseconds, as text.
			const uptime = String(Math.round(performance.now() - startedAt));
			const about = { product_code: 'TWQ064STW', device_name: 'Wall Twinkly', uptime };
			return { body: { ...OK, ...about, ...led } };
		}
		const by = headers['x-auth-token'];
		if (what === 'POST verify' && given && by === given) {
			token = given;
			return { body: OK };
		}
		if (!token || by !== token) return { status: 401 };
		switch (what) {
			case 'GET led/layout/full':
				return { body: { ...OK, source: '2d', synthesized: false, coordinates } };
			case 'GET led/mode':
				return { body: { ...OK, mode } };
			case 'POST led/mode':
				mode = body?.mode;
				return { body: OK };
			case 'POST led/out/brightness':
				return { body: OK };
		}
		return undefined;
	};
	return { take, answer };
}

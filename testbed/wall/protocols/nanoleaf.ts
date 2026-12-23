// Nanoleaf's panels: https://forum.nanoleaf.me/docs (the Open API). What isn't readable there without
// an account, and how panels really behave, is from code that others wrote for them:
// https://github.com/MylesMor/nanoleafapi,
// https://github.com/hyperion-project/hyperion.ng/blob/master/libsrc/leddevice/dev_net/LedDeviceNanoleaf.cpp
// and
// https://github.com/Pop-Code/Secretlab-MagRGB-SignalRGB-plugin#extcontrol-v2-frame-format-big-endian
import { randomBytes } from 'node:crypto';
import type { Answer, Asked } from '../json-server.ts';
import { type Lights } from '../lights.ts';

export const HTTP_PORT = 16021;
export const PORT = 60222;
const NAME = 'nanoleaf';
const PANELS = 9;
const FIRST_ID = 101;

const isPanel = (id: number) => id >= FIRST_ID && id < FIRST_ID + PANELS;

export const makeToken = () => randomBytes(16).toString('hex');

/** As if its button is always held: it gives everyone its token. */
export function nanoleaf(lights: Lights, ownToken = makeToken()) {
	/** Someone asked for external control. Until then, what comes over UDP does nothing. */
	let external = false;
	/** What it names its effect: one without a name by what kind it is. A power cut starts it anew. */
	const selected = () => (external ? '*ExtControl*' : '*Solid*');

	/** One number that it doesn't know, and it shows none of them. */
	const show = (colours: Map<number, Uint8Array>) => {
		if (colours.size === 0 || ![...colours.keys()].every(isPanel)) return lights.malformed(NAME);
		for (const [id, colour] of colours) lights.show(NAME, id - FIRST_ID, colour);
		lights.done(NAME);
	};

	/** The second version: how many, and for each a number, red, green, blue, white, and a time to change. */
	const take = (packet: Buffer) => {
		if (!external) return;
		const count = packet.length < 2 ? 0 : packet.readUInt16BE(0);
		if (packet.length !== 2 + count * 8) return lights.malformed(NAME);
		const colours = new Map<number, Uint8Array>();
		for (let at = 2; at < packet.length; at += 8) {
			colours.set(packet.readUInt16BE(at), packet.subarray(at + 2, at + 5));
		}
		show(colours);
	};

	/** The same as text, where each panel can have several pictures. This shows the last of them. */
	const showText = (text: string) => {
		const [count = 0, ...numbers] = text.trim().split(/\s+/).map(Number);
		const colours = new Map<number, Uint8Array>();
		while (numbers.length >= 2) {
			const [id = 0, pictures = 0] = numbers.splice(0, 2);
			const all = numbers.splice(0, pictures * 5);
			if (all.length === 0 || all.length !== pictures * 5 || !all.every(Number.isFinite)) break;
			colours.set(id, Uint8Array.from(all.slice(-5, -2)));
		}
		if (colours.size === count && numbers.length === 0) show(colours);
		else lights.malformed(NAME);
	};

	const positionData = Array.from({ length: PANELS }, (_, i) => ({
		panelId: FIRST_ID + i,
		x: i * 100,
		y: 0,
		o: 0,
		shapeType: 7
	}));
	const description = {
		name: 'Wall Nanoleaf',
		serialNo: 'S00000000001',
		manufacturer: 'Nanoleaf',
		firmwareVersion: '9.2.4',
		model: 'NL42',
		state: { on: { value: true }, brightness: { value: 100, max: 100, min: 0 } },
		effects: { effectsList: [] },
		panelLayout: {
			layout: { numPanels: PANELS, sideLength: 67, positionData },
			globalOrientation: { value: 0, max: 360, min: 0 }
		}
	};

	const answer = ({ method, path, body }: Asked): Answer | undefined => {
		const [token = '', what] = path.replace('/api/v1/', '').split('/');
		if (method === 'POST' && token === 'new') {
			return { body: { auth_token: ownToken } };
		}
		if (token !== ownToken) return { status: 401 };
		if (method === 'GET' && !what) {
			return { body: { ...description, effects: { ...description.effects, select: selected() } } };
		}
		if (method === 'GET' && path.endsWith('/effects/select')) return { body: selected() };
		if (method === 'GET' && path.endsWith('/state/on')) return { body: description.state.on };
		if (method === 'PUT' && what === 'effects') {
			const { animType, animData, extControlVersion } = body?.write ?? {};
			// These panels know the second version only.
			if (animType === 'extControl' && extControlVersion !== 'v2') return { status: 400 };
			if (animType !== 'extControl' && animType !== 'custom') return { status: 400 };
			external = animType === 'extControl';
			if (!external) showText(String(animData));
			return { status: 204 };
		}
		return undefined;
	};
	return { take, answer };
}

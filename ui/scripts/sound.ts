// Made-up music for a LedFx without a sound card, sent the way a browser sends its microphone.

import type { components, paths } from '../src/lib/api/generated/v2';
import { json, openSocket } from './ledfx.ts';

type Schemas = components['schemas'];

/** What API v1's websocket takes of a browser that sends sound. It has no spec. */
type AudioMessage =
	| { type: 'audio_stream_config'; data: { sampleRate: number } }
	| { type: 'audio_stream_data_v2'; data: string };

const RATE = 44_100;

/**
 * Plays two beats a second: a kick, a bass line, a chord and a hi-hat. LedFx lists it as an input
 * with this name; it only listens once that input is chosen.
 * @param url of LedFx
 */
export async function playBeat(url: string, client: string) {
	const socket = await openSocket(url, '/api/websocket');
	let id = 1;
	const send = (message: AudioMessage) =>
		socket.send(JSON.stringify({ id: id++, client, ...message }));
	send({ type: 'audio_stream_config', data: { sampleRate: RATE } });

	const started = performance.now();
	let sent = 0;
	const timer = setInterval(() => {
		const due = Math.floor(((performance.now() - started) / 1000) * RATE);
		const pcm = new Int16Array(Math.min(due - sent, RATE / 2));
		for (let i = 0; i < pcm.length; i++) {
			pcm[i] = 32_000 * Math.max(-1, Math.min(1, sample((sent + i) / RATE)));
		}
		sent += pcm.length;
		send({ type: 'audio_stream_data_v2', data: Buffer.from(pcm.buffer).toString('base64') });
	}, 20);
	return {
		stop() {
			clearInterval(timer);
			socket.close();
		}
	};
}

/** Makes LedFx listen to the input whose name has this text. */
export async function chooseInput(url: string, name: string) {
	const { inputs } = await json<Schemas['AudioDevices']>(
		await fetch(`${url}/api/v2/audio/devices`)
	);
	const input = inputs.find((each) => each.name.includes(name));
	if (!input) throw new Error(`LedFx has no input "${name}"`);
	const chosen = await fetch(`${url}/api/v2/config`, {
		method: 'PATCH',
		headers: { 'content-type': 'application/json' },
		body: JSON.stringify({
			audio: { audio_device_id: input.id }
		} satisfies paths['/api/v2/config']['patch']['requestBody']['content']['application/json'])
	});
	if (!chosen.ok) throw new Error(`LedFx refused the input: ${await chosen.text()}`);
}

const sine = (hz: number, t: number) => Math.sin(2 * Math.PI * hz * t);
const BASS = [55, 55, 82.4, 73.4];
const CHORDS = [
	[440, 554, 659],
	[494, 622, 740]
];

/** @param t seconds */
function sample(t: number) {
	const beat = (t * 2) % 1;
	const half = (t * 4) % 1;
	const kick = sine(50 + 70 * Math.exp(-beat * 18), beat / 2) * Math.exp(-beat * 7);
	const low = sine(BASS[Math.floor(t * 2) % 4] ?? 55, t) * 0.5;
	const chord = (CHORDS[Math.floor(t / 2) % 2] ?? []).reduce(
		(sum, hz) => sum + sine(hz, t) + sine(hz * 3, t) / 3,
		0
	);
	const hat = (Math.random() * 2 - 1) * Math.exp(-half * 25);
	return 0.45 * kick + 0.25 * low + 0.1 * chord * (0.4 + 0.6 * (1 - beat)) + 0.25 * hat;
}

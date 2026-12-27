import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { Asked } from '../json-server.ts';
import { Lights } from '../lights.ts';
import { artnet } from '../protocols/artnet.ts';
import { adalight } from '../protocols/adalight.ts';
import { ddp } from '../protocols/ddp.ts';
import { govee } from '../protocols/govee.ts';
import { hueStream } from '../protocols/hue.ts';
import { nanoleaf } from '../protocols/nanoleaf.ts';
import { opc, opcStream } from '../protocols/opc.ts';
import { osc } from '../protocols/osc.ts';
import { sacn } from '../protocols/sacn.ts';
import { twinkly } from '../protocols/twinkly.ts';
import { wledUdp } from '../protocols/wled-udp.ts';
import { zengge } from '../protocols/zengge.ts';

type Receiver = (lights: Lights) => (packet: Buffer) => unknown;

/** Most remember nothing between two packets. */
const each =
	(protocol: (lights: Lights, packet: Buffer) => unknown): Receiver =>
	(lights) =>
	(packet) =>
		protocol(lights, packet);

function after(receiver: Receiver, ...packets: Buffer[]) {
	const lights = new Lights(() => 0);
	const take = receiver(lights);
	for (const packet of packets) take(packet);
	const [light] = lights.list();
	return { ...light, colors: light && lights.colors(light.name) };
}

const u16 = (value: number) => [value >> 8, value & 0xff];
const RED = [255, 0, 0];
const GREEN = [0, 255, 0];
const BLUE = [0, 0, 255];

test('DDP: a frame in two packets', () => {
	// flags, sequence, data type, destination, offset in bytes (4), length (2)
	const first = Buffer.from([0x40, 1, 0x0b, 1, 0, 0, 0, 0, ...u16(6), ...RED, ...GREEN]);
	const second = Buffer.from([0x41, 1, 0x0b, 1, 0, 0, 0, 6, ...u16(3), ...BLUE]);
	assert.deepEqual(after(each(ddp), first).frames, 0);
	const { frames, colors } = after(each(ddp), first, second);
	assert.equal(frames, 1);
	assert.deepEqual(colors, ['#ff0000', '#00ff00', '#0000ff']);
});

test('DDP: other kinds of data, settings, and a place that nobody has', () => {
	const packet = (kind: number, id: number, offset = 0) => {
		const bytes = Buffer.from([0x41, 1, kind, id, 0, 0, 0, 0, ...u16(3), ...RED]);
		bytes.writeUInt32BE(offset, 4);
		return after(each(ddp), bytes);
	};
	assert.deepEqual([packet(0x13, 1).malformed, packet(0x13, 1).pixels], [1, 0]); // HSL
	assert.equal(packet(0x0b, 250).name, undefined);
	assert.deepEqual(
		[packet(0x0b, 1, 0xffff_fffc).malformed, packet(0x0b, 1, 0xffff_fffc).pixels],
		[1, 0]
	);
});

test('DDP: with a timecode, and with a white', () => {
	const timed = Buffer.from([0x51, 1, 0x0b, 1, 0, 0, 0, 0, ...u16(3), 9, 9, 9, 9, ...RED]);
	assert.deepEqual(after(each(ddp), timed).colors, ['#ff0000']);
	const rgbw = Buffer.from([0x41, 1, 0x1b, 1, 0, 0, 0, 4, ...u16(4), ...RED, 7]);
	assert.deepEqual(after(each(ddp), rgbw).colors, ['#000000', '#ff0000']);
});

/** An E1.31 data packet, field by field. */
function e131(universe: number, channels: number[], sync = 0): Buffer {
	const packet = Buffer.alloc(126 + channels.length);
	packet.writeUInt16BE(0x0010, 0);
	packet.write('ASC-E1.17', 4);
	packet.writeUInt32BE(4, 18);
	packet.writeUInt32BE(2, 40);
	packet[108] = 100; // priority
	packet.writeUInt16BE(sync, 109);
	packet.writeUInt16BE(universe, 113);
	packet[117] = 0x02;
	packet[118] = 0xa1;
	packet.writeUInt16BE(1, 121);
	packet.writeUInt16BE(channels.length + 1, 123);
	packet.set(channels, 126);
	return packet;
}

const universeOf = (color: number[]) => Array.from({ length: 170 }, () => color).flat();

test('sACN: the 171st pixel is the first of the second universe', () => {
	const { colors } = after(sacn, e131(1, universeOf(RED)), e131(2, BLUE));
	assert.equal(colors?.length, 171);
	assert.equal(colors?.[169], '#ff0000');
	assert.equal(colors?.[170], '#0000ff');
});

test('sACN: data that waits for a sync shows when that comes', () => {
	const extended = (kind: number, universe: number) => {
		const packet = Buffer.alloc(49);
		e131(1, []).copy(packet, 0, 0, 18);
		packet.writeUInt32BE(8, 18);
		packet.writeUInt32BE(kind, 40);
		packet.writeUInt16BE(universe, 45);
		return packet;
	};
	const [first, second] = [e131(1, universeOf(RED), 63999), e131(2, BLUE, 63999)];
	const discovery = extended(2, 0);
	assert.equal(after(sacn, first, second, discovery, extended(1, 7)).name, undefined);
	const { colors, malformed, frames } = after(sacn, first, second, extended(1, 63999));
	assert.deepEqual([colors?.length, colors?.[170], malformed, frames], [171, '#0000ff', 0, 1]);

	const lights = new Lights();
	const recorded: number[] = [];
	lights.watch(({ rgb }) => void recorded.push(rgb.length / 3));
	const take = sacn(lights);
	for (const packet of [first, second, extended(1, 63999)]) take(packet);
	assert.deepEqual(recorded, [171]); // whole when it is told
});

const artDmx = (universe: number, channels: number[]) =>
	Buffer.from([
		...Buffer.from('Art-Net\0'),
		0x00,
		0x50, // OpDmx, the low byte first
		...u16(14),
		0, // sequence
		0, // physical
		universe & 0xff,
		universe >> 8,
		...u16(channels.length),
		...channels
	]);

test('Art-Net: universes count from 0, and two channels of 512 stay empty', () => {
	const full = [...universeOf(RED), 1, 2];
	const { colors, frames } = after(artnet, artDmx(0, full), artDmx(1, [...GREEN, 0]));
	assert.equal(frames, 1);
	assert.equal(colors?.length, 171);
	assert.equal(colors?.[170], '#00ff00');
});

test('Art-Net: a poll is no picture', () => {
	const poll = Buffer.from([...Buffer.from('Art-Net\0'), 0x00, 0x20, ...u16(14), 0, 0]);
	assert.equal(after(artnet, poll).name, undefined);
});

test('WLED UDP: each way to say it', () => {
	const colors = (...packets: number[][]) =>
		after(each(wledUdp), ...packets.map((bytes) => Buffer.from(bytes))).colors;
	assert.deepEqual(colors([1, 2, 1, ...RED, 0, ...GREEN]), ['#00ff00', '#ff0000']); // WARLS
	assert.deepEqual(colors([2, 2, ...RED, ...GREEN]), ['#ff0000', '#00ff00']); // DRGB
	assert.deepEqual(colors([3, 2, ...RED, 0, ...GREEN, 9]), ['#ff0000', '#00ff00']); // DRGBW
	assert.deepEqual(colors([4, 2, ...u16(0), ...RED], [4, 2, ...u16(1), ...BLUE]), [
		'#ff0000',
		'#0000ff'
	]); // DNRGB
});

test('WLED UDP: it reads 1460 bytes of a packet, and no part of a pixel', () => {
	const shown = (start: number[], size: number, pixels: number) => {
		const { colors, malformed } = after(
			each(wledUdp),
			Buffer.from([...start, ...Array<number>(pixels * size).fill(255)])
		);
		assert.equal(malformed, 0);
		return colors?.length;
	};
	assert.equal(shown([2, 2], 3, 490), 486); // DRGB
	assert.equal(shown([3, 2], 4, 367), 364); // DRGBW
	assert.equal(shown([4, 2, ...u16(0)], 3, 489), 485); // DNRGB
	assert.equal(shown([4, 2, ...u16(0)], 3, 485), 485);
});

/** An OSC message: its address, and numbers. The brackets make them lists. */
function message(address: string, kinds: string, ...numbers: number[]): Buffer {
	const padded = (text: string) =>
		Buffer.from(text.padEnd((Math.floor(text.length / 4) + 1) * 4, '\0'));
	const values = Buffer.alloc(numbers.length * 4);
	numbers.forEach((value, i) => values.writeFloatBE(value, i * 4));
	return Buffer.concat([padded(address), padded(kinds), values]);
}

test('OSC: each way to say it', () => {
	const colors = (...packets: Buffer[]) => after(osc, ...packets).colors;
	const both = ['#ff0000', '#00ff00'];
	assert.deepEqual(
		colors(message('/0/dmx/0', ',[fff]', 1, 0, 0), message('/0/dmx/1', ',[fff]', 0, 1, 0)),
		both
	); // One_Argument
	assert.deepEqual(
		colors(message('/0/dmx/0', ',fff', 1, 0, 0), message('/0/dmx/1', ',fff', 0, 1, 0)),
		both
	); // Three_Arguments
	assert.deepEqual(
		colors(...[1, 0, 0, 0, 1, 0].map((value, i) => message(`/0/dmx/${i}`, ',f', value))),
		both
	); // Three_Addresses
	assert.deepEqual(colors(message('/0/dmx/0', ',[fff][fff]', 1, 0, 0, 0, 1, 0)), both); // All_To_One
});

test('Open Pixel Control: only "set the colors" is a picture', () => {
	const packet = Buffer.from([0, 0, ...u16(6), ...RED, ...GREEN]);
	assert.deepEqual(after(each(opc), packet).colors, ['#ff0000', '#00ff00']);
	assert.equal(after(each(opc), Buffer.from([0, 255, ...u16(2), 0, 1])).name, undefined);
});

test('Open Pixel Control over TCP: messages that come in pieces, or two at once', () => {
	const red = Buffer.from([0, 0, ...u16(6), ...RED, ...RED]);
	const green = Buffer.from([0, 0, ...u16(6), ...GREEN, ...GREEN]);
	const pieces = [red.subarray(0, 3), red.subarray(3, 8), Buffer.concat([red.subarray(8), green])];
	const { frames, malformed, colors } = after(opcStream, ...pieces);
	assert.deepEqual([frames, malformed, colors], [2, 0, ['#00ff00', '#00ff00']]);
});

/** The second version: panels by number, each with a white and a time to change. */
const panels = (...colors: [number, number[]][]) =>
	Buffer.from([
		...u16(colors.length),
		...colors.flatMap(([id, color]) => [...u16(id), ...color, 0, ...u16(1)])
	]);

const ask = (method: string, path: string, body?: unknown, headers = {}): Asked => ({
	method,
	path,
	headers,
	body
});

test('Nanoleaf: a picture over UDP once it was asked to listen, and one over HTTP', () => {
	const lights = new Lights();
	const { take, answer } = nanoleaf(lights);
	const { auth_token } = answer(ask('POST', '/api/v1/new'))!.body as { auth_token: string };
	const write = (write: object, token = auth_token) =>
		answer(ask('PUT', `/api/v1/${token}/effects`, { write }))?.status;
	const listen = { command: 'display', animType: 'extControl', extControlVersion: 'v2' };

	take(panels([101, RED]));
	assert.deepEqual(lights.list(), []);
	assert.equal(write(listen, 'made-up'), 401);
	assert.equal(write(listen), 204);
	take(panels([101, RED], [102, GREEN]));
	assert.deepEqual(lights.colors('nanoleaf'), ['#ff0000', '#00ff00']);
	take(panels([101, BLUE], [110, BLUE]));
	take(panels([101, BLUE]).subarray(0, -1));
	assert.deepEqual(lights.colors('nanoleaf'), ['#ff0000', '#00ff00']);
	assert.equal(lights.list()[0]?.malformed, 2);

	const animData = '2 101 1 0 255 0 0 0 102 2 255 0 0 0 5 0 0 255 0 5';
	assert.equal(write({ command: 'display', animType: 'custom', animData }), 204);
	assert.deepEqual(lights.colors('nanoleaf'), ['#00ff00', '#0000ff']);
	// It says that there are two pictures, and has one.
	write({ command: 'display', animType: 'custom', animData: '1 101 2 255 0 0 0 0' });
	assert.deepEqual(lights.colors('nanoleaf'), ['#00ff00', '#0000ff']);
	assert.equal(lights.list()[0]?.malformed, 3);
});

test('Nanoleaf: it names what it shows, and says that it is on', () => {
	const { answer } = nanoleaf(new Lights(), 'abc');
	const get = (what: string) => answer(ask('GET', `/api/v1/abc/${what}`))?.body;
	assert.equal(get('effects/select'), '*Solid*');
	const write = { animType: 'extControl', extControlVersion: 'v2' };
	answer(ask('PUT', '/api/v1/abc/effects', { write }));
	assert.equal(get('effects/select'), '*ExtControl*');
	assert.equal((get('') as { effects: { select: string } }).effects.select, '*ExtControl*');
	assert.deepEqual(get('state/on'), { value: true });
});

const razer = (hex: string) => {
	const pt = Buffer.from(hex.replaceAll(' ', ''), 'hex').toString('base64');
	return Buffer.from(JSON.stringify({ msg: { cmd: 'razer', data: { pt } } }));
};

test('Govee: a picture once it is enabled, and the answer to "how are you"', () => {
	// From PROTOCOL.md of govee_razer_led: the length is of what comes after the command.
	const enable = razer('bb 0001 b1 01 0a');
	const picture = razer('bb 0008 b0 00 02 ff0000 00ff00 01');
	const strip = (...packets: Buffer[]) => {
		const lights = new Lights();
		packets.forEach(govee(lights));
		return [lights.colors('govee'), lights.list()[0]?.malformed];
	};
	assert.deepEqual(strip(enable, picture), [['#ff0000', '#00ff00'], 0]);
	assert.deepEqual(strip(picture), [undefined, undefined]);
	assert.deepEqual(strip(enable, razer('bb 00fa b0 00 02 ff0000 00ff00 f3')), [[], 1]);
	assert.deepEqual(strip(enable, razer('bb 0008 b0 00 02 ff0000 00ff00 02')), [[], 1]);
	const number = Buffer.from('{"msg":{"cmd":"razer","data":{"pt":17}}}');
	assert.deepEqual(strip(enable, number), [[], 1]);
	const status = Buffer.from('{"msg":{"cmd":"devStatus","data":{}}}');
	assert.match(govee(new Lights())(status) ?? '', /"onOff":1/);
});

test('Twinkly: a picture in two parts, with its token, and in real time only', () => {
	const lights = new Lights();
	const { take, answer } = twinkly(lights);
	const { authentication_token: token } = answer(ask('POST', '/xled/v1/login'))!.body as {
		authentication_token: string;
	};
	const post = (path: string, body = {}) =>
		answer(ask('POST', `/xled/v1/${path}`, body, { 'x-auth-token': token }));
	const part = (number: number, bytes: number[], by = Buffer.from(token, 'base64')) =>
		Buffer.from([3, ...by, 0, 0, number, ...bytes]);
	const pixels = Array.from({ length: 400 }, (_, i) => (i < 300 ? RED : BLUE)).flat();
	const first = part(0, pixels.slice(0, 900));

	assert.equal(post('led/mode', { mode: 'rt' })?.status, 401); // verify comes first
	assert.deepEqual(post('verify')?.body, { code: 1000 });
	const get = (path: string) =>
		answer(ask('GET', `/xled/v1/${path}`, undefined, { 'x-auth-token': token }));
	assert.deepEqual(get('led/mode')?.body, { code: 1000, mode: 'movie' });
	assert.match((get('gestalt')?.body as { uptime: string }).uptime, /^\d+$/);
	take(first);
	post('led/mode', { mode: 'rt' });
	assert.deepEqual(get('led/mode')?.body, { code: 1000, mode: 'rt' });
	take(part(0, RED, Buffer.alloc(8, 9)));
	assert.deepEqual(lights.list(), []);
	take(first);
	assert.equal(lights.list()[0]?.frames, 0);
	take(part(1, pixels.slice(900)));
	assert.equal(lights.list()[0]?.frames, 1);
	const colors = lights.colors('twinkly');
	assert.deepEqual([colors?.length, colors?.[299], colors?.[300]], [400, '#ff0000', '#0000ff']);
});

/** With the sum of its bytes at the end. */
const summed = (...bytes: number[]) =>
	Buffer.from([...bytes, bytes.reduce((sum, byte) => sum + byte, 0) & 0xff]);

test('Zengge: it says what it is, turns on, and takes a color, also in one go', () => {
	const lights = new Lights();
	const talk = zengge(lights);
	const [state] = talk(summed(0x81, 0x8a, 0x8b));
	assert.equal(state?.length, 14);
	assert.deepEqual(talk(summed(0x71, 0x23, 0x0f)), [summed(0x0f, 0x71, 0x23)]);
	const color = summed(0x31, ...RED, 0, 0, 0x0f);
	assert.deepEqual(talk(Buffer.concat([color, color.subarray(0, 5)])), []);
	assert.deepEqual(lights.colors('zengge'), ['#ff0000']);
	talk(color.subarray(5));
	assert.equal(lights.list()[0]?.frames, 2);
	talk(summed(0x71, 0x24, 0x0f));
	assert.deepEqual(lights.colors('zengge'), ['#000000']);
});

test('Zengge: a color with a wrong sum is counted, and not shown', () => {
	const lights = new Lights();
	zengge(lights)(Buffer.from([0x31, ...RED, 0, 0, 0x0f, 1]));
	assert.deepEqual([lights.list()[0]?.malformed, lights.list()[0]?.pixels], [1, 0]);
});

test('Adalight: a header with a wrong check says no length', () => {
	const lights = new Lights();
	const picture = Buffer.from([...Buffer.from('Ada'), 0, 0, 0x55, ...RED]);
	adalight(lights)(Buffer.concat([Buffer.from([...Buffer.from('Ada'), 0xff, 0xff, 0]), picture]));
	assert.deepEqual(lights.colors('adalight'), ['#ff0000']);
	assert.equal(lights.list()[0]?.malformed, 1);
});

test('Adalight: a picture that comes in pieces, after something else', () => {
	const lights = new Lights();
	const take = adalight(lights);
	const picture = Buffer.from([...Buffer.from('Ada'), 0, 1, 0 ^ 1 ^ 0x55, ...RED, ...GREEN]);
	take(Buffer.concat([Buffer.from([1, 2]), picture.subarray(0, 4)]));
	take(picture.subarray(4, 9));
	assert.deepEqual(lights.list(), []);
	take(Buffer.concat([picture.subarray(9), picture]));
	assert.deepEqual(lights.colors('adalight'), ['#ff0000', '#00ff00']);
	assert.equal(lights.list()[0]?.frames, 2);
});

test('Hue: channels of an active zone, in a stream without packets', () => {
	const zone = { id: '1a8d99cc-967b-44f2-9202-43f976c0fa6b', status: 'inactive' };
	const channel = (id: number, color: number[]) => [id, ...color.flatMap((c) => [c, c])];
	const pictureFor = (id: string) =>
		Buffer.concat([
			Buffer.from('HueStream'),
			Buffer.from([2, 0, 7, 0, 0, 0, 0]),
			Buffer.from(id),
			Buffer.from([...channel(0, RED), ...channel(1, GREEN), ...channel(2, BLUE)])
		]);
	const picture = pictureFor(zone.id);
	const lights = new Lights();
	const take = hueStream(lights, zone);
	take(picture);
	assert.deepEqual(lights.list(), []);
	zone.status = 'active';
	take(picture.subarray(0, 60));
	take(Buffer.concat([picture.subarray(60), picture]));
	assert.deepEqual(lights.colors('hue'), ['#ff0000', '#00ff00', '#0000ff']);
	take(pictureFor('6eaf3b98-418d-48f3-89e4-a374cf9ef290'));
	const [light] = lights.list();
	assert.deepEqual([light?.frames, light?.malformed], [2, 1]);
});

test('a picture in several packets is told once, wherever its sender starts', () => {
	const from: [Receiver, (at: number) => Buffer][] = [
		[sacn, (at) => e131(at, RED)],
		[artnet, (at) => artDmx(at, RED)],
		[osc, (at) => message(`/0/dmx/${at}`, ',f', 1)]
	];
	for (const [protocol, packet] of from) {
		const picture = [packet(2), packet(3), packet(4)];
		assert.equal(after(protocol, ...picture, ...picture).frames, 2);
	}
});

test('a packet that was cut off is counted, and shows nothing', () => {
	const whole: [Receiver, Buffer][] = [
		[each(ddp), Buffer.from([0x41, 1, 0x0b, 1, 0, 0, 0, 0, ...u16(6), ...RED, ...GREEN])],
		[sacn, e131(1, [...RED, ...GREEN])],
		[artnet, artDmx(0, [...RED, ...GREEN])],
		[each(wledUdp), Buffer.from([2, 2, ...RED, ...GREEN])],
		[each(opc), Buffer.from([0, 0, ...u16(6), ...RED, ...GREEN])],
		[osc, message('/0/dmx/0', ',[fff][fff]', 1, 0, 0, 0, 1, 0)]
	];
	for (const [protocol, packet] of whole) {
		const cut = after(protocol, packet.subarray(0, -1));
		assert.deepEqual([cut.malformed, cut.pixels], [1, 0]);
		assert.equal(after(protocol, Buffer.alloc(0)).malformed, 1);
		// It goes on.
		assert.equal(after(protocol, packet.subarray(0, -1), packet).pixels, 2);
	}
});

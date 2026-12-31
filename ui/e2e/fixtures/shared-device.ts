// Dummy devices that several lights share, or that one light has in full.
import type { APIRequestContext } from '@playwright/test';
import { expect } from './ledfx';

export const RED = '#ff0000';
export const GREEN = '#00ff00';
export const BLUE = '#0000ff';

export interface Part {
	name: string;
	/** From the first LED to the last, and whether they run backwards. */
	leds: [start: number, end: number, invert?: boolean][];
	color?: string;
	config?: object;
}

const made: string[] = [];
export const segmentsOn = (device: string, leds: Part['leds']) =>
	leds.map(([start, end, invert = false]) => ({ device_id: device, start, end, invert }));

/** Makes a device or a light, which removeMade takes away again. */
export async function make(request: APIRequestContext, path: string, data: object) {
	const response = await request.post(path, { data });
	await expect(response, await response.text()).toBeOK();
	const thing = await response.json();
	made.push(thing.id);
	return thing;
}

export async function removeMade(request: APIRequestContext) {
	for (const id of made.splice(0).reverse()) {
		const kind = id.startsWith('dev_') ? 'devices' : 'virtuals';
		await request.delete(`/api/v2/${kind}/${id}`);
	}
}

/** A dummy device and lights on it, each in one color. One without a color stays off. */
export async function share(
	request: APIRequestContext,
	{ config, parts, own }: { config: object; parts: Part[]; own?: object }
) {
	const device = await make(request, '/api/v2/devices', {
		type: 'dummy',
		config: { name: 'Attic', ...config }
	});
	if (own) await change(request, device.own_virtual_id, { config: own });
	const ids: Record<string, string> = { [device.name]: device.own_virtual_id };
	for (const { name, leds, color, config } of parts) {
		const light = await make(request, '/api/v2/virtuals', {
			config: { name, ...config },
			segments: segmentsOn(device.id, leds)
		});
		ids[name] = light.id;
		if (color) await fill(request, light.id, color);
	}
	return {
		device: device.id as string,
		own: device.own_virtual_id as string,
		ids,
		address: `/#/devices/${device.id}`
	};
}

/**
 * Eight strips of 50 LEDs, each with a light of its own, and one light over all of them: a matrix with
 * two strips in each of its four rows.
 */
export async function eightStrips(
	request: APIRequestContext,
	{ strip = 'Strip', big = 'Stage' } = {}
) {
	const strips: { id: string; own: string; address: string }[] = [];
	for (let number = 1; number <= 8; number++) {
		const config = { name: `${strip} ${number}`, pixel_count: 50 };
		const { id, own_virtual_id: own } = await make(request, '/api/v2/devices', {
			type: 'dummy',
			config
		});
		strips.push({ id, own, address: `/#/devices/${id}` });
	}
	const segments = strips.flatMap(({ id }) => segmentsOn(id, [[0, 49]]));
	const stage = await make(request, '/api/v2/virtuals', {
		config: { name: big, rows: 4 },
		segments
	});
	return { strips, stage: stage.id as string };
}

/** Changes a light. */
export const change = async (request: APIRequestContext, light: string, data: object) =>
	expect(await request.patch(`/api/v2/virtuals/${light}`, { data })).toBeOK();

export const start = async (
	request: APIRequestContext,
	light: string,
	type: string,
	config: object
) =>
	expect(
		await request.put(`/api/v2/virtuals/${light}/effect`, { data: { type, config } })
	).toBeOK();

export const fill = (request: APIRequestContext, light: string, color: string) =>
	start(request, light, 'single_color', { color });

/** Rows of a matrix with eight LEDs in each, wired to and fro if it is a zigzag. */
export const rowsOfEight = (from: number, to: number, isZigzag = false): Part['leds'] =>
	Array.from({ length: to - from }, (_, i) => from + i).map((row) => [
		row * 8,
		row * 8 + 7,
		isZigzag && row % 2 === 1
	]);

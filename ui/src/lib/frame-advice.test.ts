import { describe, expect, test } from 'vitest';
import { adviceFor, steady, type Held } from './frame-advice';

const light = { sentFps: 60, fps: 60, signal: 80, rssi: -50 };
const rate = { fps: 60, targetFps: 62, devices: [light] };
const withLight = (changes: object) =>
	adviceFor({ ...rate, devices: [light, { ...light, ...changes }] });

describe('adviceFor', () => {
	test('nothing while all is well, or while nothing is known', () => {
		expect(adviceFor(rate)).toBeUndefined();
		expect(adviceFor({ ...rate, devices: [] })).toBeUndefined();
		expect(withLight({ sentFps: null, fps: null, rssi: null })).toBeUndefined();
	});

	test('LedFx draws much less than it aims for', () => {
		expect(adviceFor({ ...rate, fps: 46 })).toBe('computer');
		expect(adviceFor({ ...rate, fps: 47 })).toBeUndefined();
	});

	test('the Wi-Fi signal of one device is weak from -70 dBm down', () => {
		expect(withLight({ rssi: -70 })).toBe('wifi');
		expect(withLight({ rssi: -69 })).toBeUndefined();
	});

	test('a device shows much less than it is sent', () => {
		expect(withLight({ fps: 30 })).toBe('light');
		expect(withLight({ fps: 45 })).toBeUndefined();
	});

	test('not of a device that shows nothing, or that is sent less, such as a still picture', () => {
		expect(withLight({ fps: 0 })).toBeUndefined();
		expect(withLight({ sentFps: 2, fps: 2 })).toBeUndefined();
	});

	test('the computer first, and a weak signal before the light', () => {
		const devices = [{ ...light, rssi: -80, fps: 5 }];
		expect(adviceFor({ ...rate, fps: 30, devices })).toBe('computer');
		expect(adviceFor({ ...rate, devices })).toBe('wifi');
	});
});

describe('steady', () => {
	const run = (causes: (Parameters<typeof steady>[1] | undefined)[]) => {
		let held: Held = { since: 0 };
		return causes.map((cause, second) => (held = steady(held, cause, second * 1000)).shown);
	};

	test('shows a cause once it has held for five seconds', () => {
		expect(run(Array(7).fill('wifi'))).toEqual([
			undefined,
			undefined,
			undefined,
			undefined,
			undefined,
			'wifi',
			'wifi'
		]);
	});

	test('one that comes and goes is never shown', () => {
		expect(run(['wifi', 'wifi', undefined, 'wifi', 'wifi', undefined]).filter(Boolean)).toEqual([]);
	});

	test('a shown one stays through a moment without it, and goes after five seconds', () => {
		const shown = run([...Array(6).fill('wifi'), undefined, 'wifi', ...Array(6).fill(undefined)]);
		expect(shown.slice(5, 13)).toEqual(Array(8).fill('wifi'));
		expect(shown.at(-1)).toBeUndefined();
	});
});

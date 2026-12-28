import { describe, expect, test } from 'vitest';
import { adviceFor, steady, type Held } from './frame-advice';

const light = { sentFps: 60, fps: 60, signal: 80, rssi: -50, wifiSleeps: false };
const rate = { fps: 60, targetFps: 62, drawMs: 1, lateMs: 0.5, devices: [light] };
const withLight = (changes: object) =>
	adviceFor({ ...rate, devices: [light, { ...light, ...changes }] });

describe('adviceFor', () => {
	test('nothing while all is well, or while nothing is known', () => {
		expect(adviceFor(rate)).toBeUndefined();
		expect(adviceFor({ ...rate, devices: [] })).toBeUndefined();
		expect(withLight({ sentFps: null, fps: null, rssi: null })).toBeUndefined();
	});

	test('LedFx draws much less than it aims for, as the effect takes long', () => {
		const slow = { ...rate, drawMs: 20 };
		expect(adviceFor({ ...slow, fps: 46 })).toBe('effect');
		expect(adviceFor({ ...slow, fps: 47 })).toBeUndefined();
		// The same is no trouble where fewer frames are wanted.
		expect(adviceFor({ ...slow, fps: 20, targetFps: 20 })).toBeUndefined();
	});

	test('nothing when a light at 120 gets the 60 that are due, as its effect only listens', () => {
		const listens = { ...rate, fps: 60, drawMs: 5, lateMs: 3 };
		expect(adviceFor({ ...listens, targetFps: 60 })).toBeUndefined();
		// One that moves by itself is to have 120.
		expect(adviceFor({ ...listens, targetFps: 120 })).toBe('effect');
	});

	test('or as something else keeps LedFx from it', () => {
		const late = { ...rate, fps: 27, drawMs: 0.2, lateMs: 20 };
		expect(adviceFor(late)).toBe('others');
		expect(adviceFor({ ...late, drawMs: 20 })).toBe('effect');
	});

	test('nothing when neither explains it', () => {
		expect(adviceFor({ ...rate, fps: 30, drawMs: 0.1, lateMs: 1 })).toBeUndefined();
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

	test('its Wi-Fi sleeps, and it shows much less than it is sent', () => {
		expect(withLight({ fps: 38, wifiSleeps: true })).toBe('sleep');
		expect(withLight({ fps: 38, wifiSleeps: true, rssi: -80 })).toBe('sleep');
		// Many lights run well with it.
		expect(withLight({ fps: 58, wifiSleeps: true })).toBeUndefined();
		// Never a guess.
		expect(withLight({ fps: 38, wifiSleeps: null })).toBe('light');
		// Another light's sleep is no reason.
		const devices = [
			{ ...light, wifiSleeps: true },
			{ ...light, fps: 38 }
		];
		expect(adviceFor({ ...rate, devices })).toBe('light');
	});

	test('the effect first, and a weak signal before the light', () => {
		const devices = [{ ...light, rssi: -80, fps: 5 }];
		expect(adviceFor({ ...rate, fps: 30, drawMs: 30, devices })).toBe('effect');
		expect(adviceFor({ ...rate, devices })).toBe('wifi');
	});
});

describe('steady', () => {
	const run = (causes: (Parameters<typeof steady>[1] | undefined)[]) => {
		let held: Held = { since: 0 };
		return causes.map((cause, second) => (held = steady(held, cause, second * 1000)).shown);
	};

	test('shows a cause once it has held for five seconds', () => {
		expect(run(Array(7).fill('effect'))).toEqual([
			undefined,
			undefined,
			undefined,
			undefined,
			undefined,
			'effect',
			'effect'
		]);
	});

	test('one that comes and goes is never shown', () => {
		expect(
			run(['effect', 'effect', undefined, 'effect', 'effect', undefined]).filter(Boolean)
		).toEqual([]);
	});

	test('a shown one stays through a moment without it, and goes after five seconds', () => {
		const shown = run([
			...Array(6).fill('effect'),
			undefined,
			'effect',
			...Array(6).fill(undefined)
		]);
		expect(shown.slice(5, 13)).toEqual(Array(8).fill('effect'));
		expect(shown.at(-1)).toBeUndefined();
	});

	test('what the light says of itself has to hold longer than one answer lasts', () => {
		expect(run(Array(15).fill('light')).filter(Boolean)).toEqual([]);
		expect(run(Array(16).fill('light')).at(-1)).toBe('light');
		// As after somebody raised the frames per second: the answer is from before.
		expect(run([...Array(12).fill('light'), ...Array(8).fill(undefined)]).filter(Boolean)).toEqual(
			[]
		);
		// The Wi-Fi was good for one answer only.
		const shown = run([...Array(16).fill('wifi'), ...Array(10).fill(undefined), 'wifi']);
		expect(shown.at(-1)).toBe('wifi');
	});
});

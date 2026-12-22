// The MIDI and gamepad mappings that the UI before this one kept in the browser. A later LedFx takes them
// over, so they are only ever read here: nothing may change or clear that key.
const KEY = 'ledfx-storage';

/** What the later LedFx needs. The key holds much more, which stays out of the file. */
const PARTS = [
	'midiMapping',
	'midiColors',
	'midiInput',
	'midiOutput',
	'midiType',
	'midiModel',
	'mapping', // of gamepads
	'analogBrightness'
];
/** Every gamepad starts with these. */
const GAMEPAD_DEFAULTS: Record<string, string> = {
	0: 'play/pause',
	9: 'padscreen',
	12: 'brightness-up',
	13: 'brightness-down'
};

type Buttons = Record<string, { command?: string; payload?: unknown } | null>;

/** In the shape of the previous UI's own midiMapping.json, and more. Undefined when nobody made any. */
export function oldMappings(
	read = () => localStorage.getItem(KEY)
): Record<string, unknown> | undefined {
	try {
		const { state } = JSON.parse(read() ?? '{}') as {
			state?: Record<string, unknown>;
		};
		if (!state) return undefined;
		const isMade =
			buttonsIn(state.midiMapping).some(hasMidi) ||
			buttonsIn(state.mapping).some(isChanged) ||
			Object.values(state.analogBrightness ?? {}).some(Boolean);
		if (!isMade) return undefined;
		return Object.fromEntries(PARTS.filter((key) => key in state).map((key) => [key, state[key]]));
	} catch {
		return undefined; // storage is off, or it holds something else
	}
}

const buttonsIn = (controllers: unknown) => Object.values(controllers ?? {}) as Buttons[];
/** A button that nobody set has only its number. */
const hasMidi = (buttons: Buttons) =>
	Object.values(buttons).some((button) =>
		Object.keys(button ?? {}).some((key) => key !== 'buttonNumber')
	);
const isChanged = (buttons: Buttons) =>
	Object.keys({ ...GAMEPAD_DEFAULTS, ...buttons }).some(
		(key) => buttons[key]?.command !== GAMEPAD_DEFAULTS[key] || buttons[key]?.payload !== undefined
	);

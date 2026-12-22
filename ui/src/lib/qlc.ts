// What the buttons, sliders and switches of QLC+ get from LedFx.

/** A level from 0 to 255 for a slider, and to the others what happens to them. */
export type QlcValue = number | 'press' | 'release' | 'on' | 'off';

/** Lets a button go, or turns something off. An older LedFx stored a number for those too. */
export const isLettingGo = (value: QlcValue): boolean =>
	value === 'release' || value === 'off' || value === 0;

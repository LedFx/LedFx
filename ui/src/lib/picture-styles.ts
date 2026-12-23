import type { CoverStyle } from './api/types';
import { m } from './paraglide/messages.js';

/** The gradients that LedFx makes of a picture's colours, from as they are to the strongest. */
export const PICTURE_STYLES: { key: CoverStyle; label: () => string }[] = [
	{ key: 'led_safe', label: m.picture_style_soft },
	{ key: 'led_punchy', label: m.picture_style_vivid },
	{ key: 'led_max', label: m.picture_style_strong }
];

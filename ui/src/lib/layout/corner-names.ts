import { m } from '$lib/paraglide/messages.js';
import type { Corner } from './layout';

export const CORNER_NAMES: Record<Corner, () => string> = {
	'top-left': m.corner_top_left,
	'top-right': m.corner_top_right,
	'bottom-left': m.corner_bottom_left,
	'bottom-right': m.corner_bottom_right
};

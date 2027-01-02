// What the builder's components are given. Nothing here calls LedFx.
import type { Heard } from '$lib/api/live';
import type { LightLost } from '$lib/api/v2/effect-drafts';

/** A kind of layer or mask, and the schema of its settings. */
export interface NodeType {
	id: string;
	name: string;
	/** One line. */
	help?: string;
	schema: unknown;
}

/** Calls the listener with what the draft hears, until the returned function is called. */
export type OnHeard = (listener: (heard: Heard) => void) => () => void;

/** What is wrong with a formula. position counts characters from 0. */
export interface FormulaProblem {
	message: string;
	position?: number;
}

/** What the light and the draft are doing now. */
export interface DraftState {
	/** The light it was put on last, by name. */
	light: string;
	/** What that light does by itself, by name. None: it has no effect. */
	before?: string;
	/** That is the effect that is being changed, as it was saved. */
	isSameEffect: boolean;
	isOn: boolean;
	/** No light shows it, and this page does. */
	isOnScreen: boolean;
	/** Whether it was on a light at any time. */
	wasShown: boolean;
	/** Why it is off the light, unless somebody took it off here. */
	lost?: LightLost | 'ended';
	/** LedFx refused the last change, or can't draw it, so the one before it shows. */
	isStale: boolean;
	slowed?: 'half_size' | 'half_rate';
	/** The layer that takes the most time then, by name. Left out when there is no other. */
	slowest?: string;
	/** It hears a made-up beat in place of the sound. */
	hearsTest: boolean;
	/** No layer shows. */
	isDark: boolean;
}

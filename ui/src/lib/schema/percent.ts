import { m } from '$lib/paraglide/messages.js';

// Some numbers are a share of a whole, which people see and type as a percentage. LedFx says which
// (x-ledfx-percent-of), and what their 100% is. They only change on the screen: whatever a control
// takes or reports is LedFx's own number.

/** As people see it. of: the value that is 100%. Without it the number stays as it is. */
export const toShown = (value: number, of?: number) =>
	of === undefined ? value : Number(((value / of) * 100).toPrecision(12));

/** What somebody typed, as LedFx has it: 35 is 0.35, and not 0.35000000000000003. */
export const fromShown = (typed: number, of?: number) =>
	of === undefined ? typed : Number(((typed / 100) * of).toPrecision(12));

/** With its unit, which only a percentage has here. */
export const withUnit = (text: string, of?: number) =>
	of === undefined ? text : m.shared_percent({ number: text });

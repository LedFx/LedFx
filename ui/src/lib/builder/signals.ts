// What a setting can follow in the sound, as LedFx lists it (/effect-nodes, "sources").
import type { getEffectNodes } from '$lib/api/v2/effect-definitions';

export type Signal = Awaited<ReturnType<typeof getEffectNodes>>['signals'][number];

/** The ones most people want to follow, shown before "More". */
export const COMMON: readonly string[] = ['bass', 'beat', 'kick', 'volume', 'mids'];

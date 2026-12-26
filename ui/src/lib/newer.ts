// A newer LedFx than the one that runs.
import type { Release, Updates } from '$lib/api/types';

export const newerOf = (updates: Updates | null): Release | undefined =>
	(updates?.status === 'available' && updates.latest) || undefined;

/**
 * The one to tell of without being asked. Home Assistant tells of new versions of its apps itself,
 * and whoever runs LedFx from its code gets it in their own way.
 */
export const newsOf = (updates: Updates | null): Release | undefined =>
	updates?.installation === 'home_assistant' || updates?.installation === 'source'
		? undefined
		: newerOf(updates);

/** Its page on GitHub. The address comes from outside: a link may only lead to a page, not run anything. */
export const pageOf = ({ url }: Release): string | undefined =>
	url.startsWith('https://') ? url : undefined;

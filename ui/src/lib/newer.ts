// A newer LedFx than the one that runs.
import type { Release, Updates } from '$lib/api/types';
import type { LedFx } from '$lib/state/ledfx.svelte';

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

/** LedFx installs it itself, or can once it has checked it. */
export const installsItself = (updates: Updates): boolean =>
	updates.can_install || updates.cannot_install_message?.key === 'update_being_checked';

/** Its page on GitHub. The address comes from outside: a link may only lead to a page, not run anything. */
export const pageOf = ({ url }: Release): string | undefined =>
	url.startsWith('https://') ? url : undefined;

/**
 * Whether LedFx looks for a newer one by itself. Null: nobody has said so yet, which is a no.
 * Undefined where it never does, so there is nothing to ask or to turn on.
 */
export function looksByItself({
	config,
	system,
	updates
}: Pick<LedFx, 'config' | 'system' | 'updates'>): boolean | null | undefined {
	if (!system?.is_release || system.offline) return undefined;
	if (!updates || updates.installation === 'home_assistant') return undefined;
	return config.check_for_updates as boolean | null;
}

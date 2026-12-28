import type { System } from './api/types';

/**
 * A page of LedFx's guide, for this version of it. Until a version is out, "stable" is the one before
 * it: a candidate, such as 3.0.0rc1, has the newest guide.
 */
export function docsUrl(system: Pick<System, 'is_release' | 'version'> | undefined, page = '') {
	const isFinal = system?.is_release && /^[\d.]+$/.test(system.version);
	return `https://docs.ledfx.app/en/${isFinal ? 'stable' : 'latest'}/${page}`;
}

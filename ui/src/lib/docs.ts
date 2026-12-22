/** A page of LedFx's guide, for this version of it. */
export const docsUrl = (isRelease: boolean, page = '') =>
	`https://docs.ledfx.app/en/${isRelease ? 'stable' : 'latest'}/${page}`;

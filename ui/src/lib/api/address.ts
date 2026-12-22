// Where LedFx is: at the folder of this page. A proxy may serve it from another than the root, as
// Home Assistant does with its apps, so no address may start with a "/".

export function folderOf(pathname: string): string {
	return pathname.slice(0, pathname.lastIndexOf('/'));
}

/** What every path of LedFx's API comes after. */
export const ROOT = folderOf(location.pathname);

/**
 * A small picture of one that LedFx has, or that it gets from a web address.
 * version: changes when the picture does, for one that keeps its address.
 */
export function thumbnailUrl(src: string, { size = 128, moving = false, version = '' } = {}) {
	const query = new URLSearchParams({ src, size_px: String(size), animated: String(moving) });
	if (version) query.set('version', version);
	return `${ROOT}/api/v2/images/thumbnail?${query}`;
}

export function websocketUrl(path: string, { protocol, host, pathname }: Location = location) {
	return `${protocol === 'https:' ? 'wss' : 'ws'}://${host}${folderOf(pathname)}${path}`;
}

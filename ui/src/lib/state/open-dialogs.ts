// The dialogs, menus and pickers that are open, the one on top last.
const dialogs: (() => void)[] = [];

/** Returns what takes it off the list, once it has closed. */
export function watchDialog(close: () => void): () => void {
	dialogs.push(close);
	return () => {
		const at = dialogs.indexOf(close);
		if (at >= 0) dialogs.splice(at, 1);
	};
}

/** Whether there was one. */
export function closeTopDialog(): boolean {
	const close = dialogs.at(-1);
	close?.();
	return close !== undefined;
}

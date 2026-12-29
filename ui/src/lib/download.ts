/** Gives the user a file. */
export function download(name: string, file: Blob) {
	const url = URL.createObjectURL(file);
	Object.assign(document.createElement('a'), { href: url, download: name }).click();
	setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/** Gives the user a text as a file. The day goes into its name. */
export function downloadText(name: string, extension: string, text: string, type = 'text/plain') {
	const day = new Date().toLocaleDateString('sv'); // 2026-12-21
	download(`${name}-${day}.${extension}`, new Blob([text], { type }));
}

export const downloadJson = (name: string, value: unknown) =>
	downloadText(name, 'json', JSON.stringify(value, null, '\t'), 'application/json');

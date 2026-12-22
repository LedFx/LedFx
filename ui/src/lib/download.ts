/** Gives the user a text as a file. The day goes into its name. */
export function downloadText(name: string, extension: string, text: string, type = 'text/plain') {
	const url = URL.createObjectURL(new Blob([text], { type }));
	const day = new Date().toLocaleDateString('sv'); // 2026-12-21
	Object.assign(document.createElement('a'), {
		href: url,
		download: `${name}-${day}.${extension}`
	}).click();
	setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

export const downloadJson = (name: string, value: unknown) =>
	downloadText(name, 'json', JSON.stringify(value, null, '\t'), 'application/json');

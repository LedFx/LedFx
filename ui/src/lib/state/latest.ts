/**
 * Wraps a read so that it runs once at a time. A call during a run leads to one more run after it,
 * so the last result is never older than the last call.
 */
export function latest(read: () => Promise<void>): () => Promise<void> {
	let running: Promise<void> | undefined;
	let again = false;
	const loop = async () => {
		do {
			again = false;
			await read();
		} while (again);
	};
	return () => {
		if (running) again = true;
		else running = loop().finally(() => (running = undefined));
		return running;
	};
}

/**
 * Finds whole pictures in bytes that come in pieces.
 * start: what each begins with. lengthOf: how long it is, once enough of it is there.
 */
export function pictures(
	start: string,
	lengthOf: (bytes: Buffer) => number | undefined,
	take: (picture: Buffer) => void
): (bytes: Buffer) => void {
	let waiting = Buffer.alloc(0);
	return (bytes) => {
		waiting = Buffer.concat([waiting, bytes]);
		for (;;) {
			const at = waiting.indexOf(start);
			// Keep what may be the beginning of a start.
			waiting = waiting.subarray(at < 0 ? Math.max(0, waiting.length - start.length + 1) : at);
			const length = at < 0 ? undefined : lengthOf(waiting);
			if (length === undefined || waiting.length < length) return;
			take(waiting.subarray(0, length));
			waiting = waiting.subarray(length);
		}
	};
}

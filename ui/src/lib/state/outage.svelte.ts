/** A connection that is back so soon was never away for anybody: a line that comes and goes is a flash. */
export const GAP_MS = 1000;
/**
 * As the page is left, Firefox closes the connection at once, but shows the page until the next one
 * answers. It has this long, as the page may stay after all: with a download, or when somebody says so.
 */
export const LEAVING_MS = 10_000;

/** Whether LedFx has been away for long enough to say so. */
export class Outage {
	isFelt = $state(false);
	#since?: number;
	#leftAt = -Infinity;
	#timer?: ReturnType<typeof setTimeout>;

	/** Each time that it isn't there. */
	begins(): void {
		this.#since ??= Date.now();
		this.#wait();
	}

	ends(): void {
		clearTimeout(this.#timer);
		this.#since = undefined;
		this.isFelt = false;
	}

	/** The page is about to go. */
	leaves = (): void => {
		this.#leftAt = Date.now();
		this.#wait();
	};

	#wait(): void {
		if (this.#since === undefined || this.isFelt) return;
		clearTimeout(this.#timer);
		const at = Math.max(this.#since + GAP_MS, this.#leftAt + LEAVING_MS);
		this.#timer = setTimeout(() => (this.isFelt = true), at - Date.now());
	}
}

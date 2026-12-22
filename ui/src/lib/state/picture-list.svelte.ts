import type { Picture } from '$lib/api/types';
import { byName } from '$lib/text';
import type { LedFx } from './ledfx.svelte';

/** The pictures that LedFx has, for the dialog to choose one. */
export class PictureList {
	/** Undefined until they were read. */
	all = $state.raw<Picture[]>();
	#ledfx: LedFx;
	#begun = 0;
	#shown = 0;

	constructor(ledfx: LedFx) {
		this.#ledfx = ledfx;
	}

	/** Two can run at once: an older answer doesn't replace a newer one. */
	read = async (): Promise<void> => {
		const turn = ++this.#begun;
		const all = await this.#ledfx.api.pictures();
		if (turn < this.#shown) return;
		this.#shown = turn;
		this.all = all.toSorted(byName);
	};

	/** Reads them now and at each change, until the returned function is called. */
	follow(): () => void {
		// Without the list the chosen one still shows. The dialog says why there is none.
		const again = () => void this.read().catch(() => (this.all ??= []));
		again();
		return this.#ledfx.onPicturesChanged(again);
	}
}

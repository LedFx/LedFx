// What changed in LedFx. A notice has no values: whoever hears it reads again.
import type { components } from './generated/live';
import type { LiveSocket } from './live-socket';

type Schemas = components['schemas'];
export type Resource = Schemas['Resource'];
export type Notice = Schemas['ResourceNotice'];

export interface NoticesOptions {
	/** What to hear about. */
	resources: readonly Resource[];
	/**
	 * LedFx has said that it will tell, so what is read over REST from then on can't miss a change
	 * (LedFx's docs/api_v2.md, "The websocket"). That is so after each reconnect too. It is also
	 * called when LedFx refuses: a UI that may miss a change beats none.
	 */
	onReady: () => void;
}

export class Notices {
	#listeners = new Set<(notices: Notice[]) => void>();

	constructor(socket: LiveSocket, { resources, onReady }: NoticesOptions) {
		socket.open(
			{ type: 'subscribe_changes', resources: [...resources] },
			{
				onAnswer: onReady,
				onMessage: ({ changes }) => {
					for (const pass of this.#listeners) pass(changes);
				}
			}
		);
	}

	/** Calls the listener with the notices about these resources, until the returned function is called. */
	on(resources: readonly Resource[], listener: (notices: Notice[]) => void): () => void {
		const wanted: readonly string[] = resources;
		const pass = (notices: Notice[]) => {
			const about = notices.filter(({ resource }) => wanted.includes(resource));
			if (about.length > 0) listener(about);
		};
		this.#listeners.add(pass);
		return () => this.#listeners.delete(pass);
	}
}

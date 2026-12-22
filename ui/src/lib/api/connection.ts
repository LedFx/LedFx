// One websocket to LedFx that comes back by itself. What is said over it is for its user: ./live-socket.

export interface ConnectionOptions {
	url: string;
	onOpen: () => void;
	onMessage: (data: string | ArrayBuffer) => void;
	/** It opens again by itself, with growing pauses. */
	onLost?: () => void;
	open?: (url: string) => WebSocket;
}

export const FIRST_RETRY_MS = 500;
export const LAST_RETRY_MS = 10_000;
const OPEN = 1;

/** Sent: the messages that go over it. */
export class Connection<Sent extends object> {
	#options: ConnectionOptions;
	#socket: WebSocket | undefined;
	#retryMs = FIRST_RETRY_MS;
	#timer: ReturnType<typeof setTimeout> | undefined;
	#closed = false;

	constructor(options: ConnectionOptions) {
		this.#options = options;
	}

	connect = (): void => {
		const { url, open = (url) => new WebSocket(url), onOpen, onMessage } = this.#options;
		const socket = open(url);
		this.#socket = socket;
		socket.binaryType = 'arraybuffer';
		socket.onopen = () => {
			this.#retryMs = FIRST_RETRY_MS;
			onOpen();
		};
		socket.onmessage = ({ data }: MessageEvent<string | ArrayBuffer>) => onMessage(data);
		socket.onclose = () => {
			if (this.#socket === socket) this.#lost();
		};
	};

	close = (): void => {
		this.#closed = true;
		clearTimeout(this.#timer);
		this.#socket?.close();
	};

	/** Gives up on a connection that seems dead. Its close could take long to be told, so nobody waits. */
	drop(): void {
		const socket = this.#socket;
		if (!socket || !this.isOpen) return;
		socket.onmessage = null;
		this.#socket = undefined;
		socket.close();
		this.#lost();
	}

	/** Does nothing while there is no connection. */
	send(message: Sent): void {
		if (this.isOpen) this.#socket?.send(JSON.stringify(message));
	}

	get isOpen(): boolean {
		return this.#socket?.readyState === OPEN;
	}

	#lost(): void {
		if (this.#closed) return;
		this.#options.onLost?.();
		this.#timer = setTimeout(this.connect, this.#retryMs);
		this.#retryMs = Math.min(this.#retryMs * 2, LAST_RETRY_MS);
	}
}

// API v2's websocket: one connection for everything LedFx tells by itself. Each message that opens
// something has an id, and what comes for it names that id. It is all opened again after a reconnect.
//
// A connection can die without a close, as when a phone slept, and LedFx's pings are not for a page to
// see. So after a silence LedFx is asked for something, and without an answer the connection is dropped.
//
// Who says what comes from LedFx's spec (generated/live-messages.ts): which messages there are, what is
// in them, and what comes after which. A change of it that this app doesn't follow fails to compile.
import { Connection, type ConnectionOptions } from './connection';
import {
	BINARY_KINDS,
	BINARY_LAYOUTS,
	OPENS,
	SERVER_MESSAGES,
	type ClientMessages,
	type ServerMessages
} from './generated/live-messages';

/** So long without a message, and LedFx is asked whether it is there. */
export const QUIET_MS = 30_000;
/** So long it has to answer. */
export const ANSWER_MS = 5000;

type ClientMessage = ClientMessages[keyof ClientMessages];
export type ServerMessage = ServerMessages[keyof ServerMessages];

type OpeningType = keyof typeof OPENS;
type Opening<Type extends OpeningType> = { type: Type } & Omit<ClientMessages[Type], 'id' | 'type'>;
type FormOf<Name> = Name extends keyof ServerMessages
	? ServerMessages[Name]
	: Name extends keyof typeof BINARY_KINDS
		? ArrayBuffer
		: never;
/** What comes after a message of this type: messages, or bytes. */
type Opened<Type extends OpeningType> = FormOf<(typeof OPENS)[Type][number]>;

interface Listeners<Type extends OpeningType> {
	onMessage: (message: Opened<Type>) => void;
	/** LedFx has taken it or refused it. After each reconnect too. */
	onAnswer?: () => void;
}
interface Open {
	message: ClientMessage;
	/** The names of what may come. Nothing else gets to onMessage. */
	brings: readonly string[];
	onMessage: (message: never) => void;
	onAnswer?: () => void;
}

type BinaryName = keyof typeof BINARY_KINDS;
const BINARY_NAMES = Object.keys(BINARY_KINDS) as BinaryName[];

export class LiveSocket {
	#connection: Connection<ClientMessage>;
	#open = new Map<number, Open>();
	#nextId = 1;
	#heard = 0;
	#quiet: ReturnType<typeof setTimeout> | undefined;
	/** Runs while an answer is awaited. */
	#deadline: ReturnType<typeof setTimeout> | undefined;

	constructor(options: Pick<ConnectionOptions, 'url' | 'open' | 'onLost'>) {
		this.#connection = new Connection({
			...options,
			onLost: () => {
				this.#rest();
				options.onLost?.();
			},
			onOpen: () => {
				this.#heard = Date.now();
				this.#watch();
				for (const { message } of this.#open.values()) this.#connection.send(message);
			},
			onMessage: (data) => {
				this.#heard = Date.now();
				if (this.#deadline !== undefined) {
					this.#rest();
					this.#watch();
				}
				if (typeof data !== 'string') return this.#receivedBinary(data);
				const message: unknown = JSON.parse(data);
				if (isServerMessage(message)) this.#received(message);
			}
		});
	}

	connect = (): void => {
		document.addEventListener('visibilitychange', this.#look);
		window.addEventListener('online', this.#look);
		this.#connection.connect();
	};

	close = (): void => {
		document.removeEventListener('visibilitychange', this.#look);
		window.removeEventListener('online', this.#look);
		this.#rest();
		this.#connection.close();
	};

	/** The page shows again, or the network is back: the connection may have died meanwhile. */
	#look = (): void => {
		if (document.hidden) this.#rest();
		else this.#ask();
	};

	/** No timer runs for a page that is hidden. */
	#watch(ms = QUIET_MS): void {
		clearTimeout(this.#quiet);
		if (document.hidden) return;
		this.#quiet = setTimeout(() => {
			const quiet = Date.now() - this.#heard;
			if (quiet < QUIET_MS) this.#watch(QUIET_MS - quiet);
			else this.#ask();
		}, ms);
	}

	/** Closing what was never opened does nothing, and LedFx answers it. */
	#ask(): void {
		if (!this.#connection.isOpen || this.#deadline !== undefined) return;
		this.#connection.send({ id: this.#nextId++, type: 'close' });
		this.#deadline = setTimeout(() => this.#connection.drop(), ANSWER_MS);
	}

	#rest(): void {
		clearTimeout(this.#quiet);
		clearTimeout(this.#deadline);
		this.#deadline = undefined;
	}

	/** Opens something until the returned function is called. */
	open<Type extends OpeningType>(opening: Opening<Type>, listeners: Listeners<Type>): () => void {
		const id = this.#nextId++;
		const message = { ...opening, id } as unknown as ClientMessages[Type];
		this.#open.set(id, { message, brings: OPENS[opening.type], ...listeners });
		this.#connection.send(message);
		return () => {
			if (this.#open.delete(id)) this.#connection.send({ id, type: 'close' });
		};
	}

	#receivedBinary(data: ArrayBuffer): void {
		const header = new DataView(data);
		const name = BINARY_NAMES.find((name) => isKind(name, data));
		if (!name) return;
		const about = this.#open.get(header.getUint32(BINARY_LAYOUTS[name].id, true));
		if (about?.brings.includes(name)) about.onMessage(data as never);
	}

	#received(message: ServerMessage): void {
		if (message.type === 'hello') return;
		if (message.type === 'error') console.warn('LedFx refused a message', message.problem);
		if (message.id === null) return;
		const about = this.#open.get(message.id);
		if (message.type === 'ok' || message.type === 'error') about?.onAnswer?.();
		else if (about?.brings.includes(message.type)) about.onMessage(message as never);
	}
}

/** LedFx's clients ignore messages that they don't know: a later version can have more. */
function isServerMessage(message: unknown): message is ServerMessage {
	const { type } = (message ?? {}) as { type?: unknown };
	return (SERVER_MESSAGES as readonly unknown[]).includes(type);
}

/** Whether a binary message has this name. The first byte says it, and has the same place in all of them. */
export function isKind(name: BinaryName, message: ArrayBuffer): boolean {
	const { kind, data } = BINARY_LAYOUTS[name];
	return message.byteLength >= data && new DataView(message).getUint8(kind) === BINARY_KINDS[name];
}

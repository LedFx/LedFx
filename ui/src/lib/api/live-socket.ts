// API v2's websocket: one connection for everything LedFx tells by itself. Each message that opens
// something has an id, and what comes for it names that id. It is all opened again after a reconnect.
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

	constructor(options: Pick<ConnectionOptions, 'url' | 'open' | 'onLost'>) {
		this.#connection = new Connection({
			...options,
			onOpen: () => {
				for (const { message } of this.#open.values()) this.#connection.send(message);
			},
			onMessage: (data) => {
				if (typeof data !== 'string') return this.#receivedBinary(data);
				const message: unknown = JSON.parse(data);
				if (isServerMessage(message)) this.#received(message);
			}
		});
	}

	connect = () => this.#connection.connect();
	close = () => this.#connection.close();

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

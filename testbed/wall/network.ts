import { createSocket, type RemoteInfo, type Socket } from 'node:dgram';
import { createServer } from 'node:net';
import { once } from 'node:events';
import { networkInterfaces } from 'node:os';

/** Its address on the network of the test bed. Alone, without a network: this machine's own. */
export const OWN_ADDRESS =
	Object.values(networkInterfaces())
		.flat()
		.find((address) => address && !address.internal && address.family === 'IPv4')?.address ??
	'127.0.0.1';

/** A port that takes packets. It is open from the start. */
export interface Port {
	open(): Promise<void>;
	/** Nothing is taken from now on. */
	close(): void;
}

/**
 * Takes every packet that comes to a port.
 * groups: the multicast addresses it listens to as well. There is no default route to choose the
 * interface by, so it is named.
 * at: the only address it listens to. Such a port gets no multicast.
 */
export function receive(
	port: number,
	take: (packet: Buffer, from: RemoteInfo) => void,
	{ groups = [], at }: { groups?: string[]; at?: string } = {}
): Port {
	let socket: Socket | undefined;
	let opened: Promise<void>;
	const listen = async (from: Socket) => {
		from.on('message', take);
		from.bind(port, at);
		// Closed before that, it never listens.
		await Promise.race([once(from, 'listening'), once(from, 'close')]);
		if (from !== socket) return;
		for (const group of groups) from.addMembership(group, OWN_ADDRESS);
	};
	const open = () => {
		if (!socket) {
			socket = createSocket({ type: 'udp4', reuseAddr: true });
			opened = listen(socket);
		}
		return opened;
	};
	const close = () => {
		socket?.close();
		socket = undefined;
	};
	void open();
	return { open, close };
}

export function send(packet: string, port: number, address: string): void {
	const socket = createSocket('udp4');
	socket.send(packet, port, address, () => socket.close());
}

/** Takes connections over TCP. begin: what a new one does with its bytes, and may answer. */
export function serve(port: number, begin: () => (bytes: Buffer) => Buffer[] | void): void {
	createServer((connection) => {
		const take = begin();
		connection.on('data', (bytes) =>
			take(Buffer.from(bytes))?.forEach((answer) => connection.write(answer))
		);
		connection.on('error', () => connection.destroy()); // LedFx has gone
	}).listen(port);
}

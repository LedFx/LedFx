import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { Connection, FIRST_RETRY_MS } from './connection';
import { FakeSockets } from './fake-sockets';

let server: FakeSockets;
const [onOpen, onMessage, onLost] = [vi.fn(), vi.fn(), vi.fn()];
const connect = () => {
	const connection = new Connection<{ id: number }>({
		url: server.url,
		open: server.open,
		onOpen,
		onMessage,
		onLost
	});
	connection.connect();
	return connection;
};

beforeEach(() => {
	vi.useFakeTimers();
	server = new FakeSockets();
});
afterEach(() => {
	vi.useRealTimers();
	vi.clearAllMocks();
});

test('reconnects with growing pauses, which start again once it is open', () => {
	connect();
	server.latest.accept();
	server.latest.close();
	expect(onLost).toHaveBeenCalledOnce();
	vi.advanceTimersByTime(FIRST_RETRY_MS);
	expect(server.opened).toHaveLength(2);
	server.latest.close();
	vi.advanceTimersByTime(FIRST_RETRY_MS);
	expect(server.opened).toHaveLength(2);
	vi.advanceTimersByTime(FIRST_RETRY_MS);
	expect(server.opened).toHaveLength(3);
	server.latest.accept();
	expect(onOpen).toHaveBeenCalledTimes(2);
	server.latest.close();
	vi.advanceTimersByTime(FIRST_RETRY_MS);
	expect(server.opened).toHaveLength(4);
});

test('stays closed when closed', () => {
	const connection = connect();
	server.latest.accept();
	connection.close();
	vi.advanceTimersByTime(60_000);
	expect(server.opened).toHaveLength(1);
	expect(onLost).not.toHaveBeenCalled();
});

test('sends nothing while it is not open', () => {
	const connection = connect();
	connection.send({ id: 1 });
	server.latest.accept();
	connection.send({ id: 2 });
	expect(server.latest.sent).toEqual([{ id: 2 }]);
});

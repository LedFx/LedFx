import { beforeEach, expect, test, vi } from 'vitest';
import { FakeSockets } from './fake-sockets';
import { LiveSocket, type ServerMessage } from './live-socket';
import { Notices, type Notice } from './notices';

let server: FakeSockets;
let notices: Notices;
const onReady = vi.fn();
const change = (resource: Notice['resource'], id: string | null = null): Notice => ({
	resource,
	id,
	change: 'changed'
});
const say = (message: ServerMessage) => server.latest.receive(message);

beforeEach(() => {
	vi.clearAllMocks();
	server = new FakeSockets();
	const socket = new LiveSocket(server);
	notices = new Notices(socket, { resources: ['scene', 'preset'], onReady });
	socket.connect();
	server.latest.accept();
});

test('is ready once LedFx has said that it will tell', () => {
	expect(server.latest.sent).toEqual([
		{ type: 'subscribe_changes', id: 1, resources: ['scene', 'preset'] }
	]);
	expect(onReady).not.toHaveBeenCalled();
	say({ type: 'ok', id: 1, fps: null });
	expect(onReady).toHaveBeenCalledOnce();
});

test('tells each listener about its own resources, until it stops listening', () => {
	const [scenes, all] = [vi.fn(), vi.fn()];
	const stop = notices.on(['scene'], scenes);
	notices.on(['scene', 'preset'], all);
	say({ type: 'changes', id: 1, changes: [change('preset', 'bars')] });
	expect(scenes).not.toHaveBeenCalled();
	expect(all).toHaveBeenCalledExactlyOnceWith([change('preset', 'bars')]);

	say({ type: 'changes', id: 1, changes: [change('scene'), change('news')] });
	expect(scenes).toHaveBeenCalledExactlyOnceWith([change('scene')]);
	stop();
	say({ type: 'changes', id: 1, changes: [change('scene')] });
	expect(scenes).toHaveBeenCalledOnce();
});

test('ignores a message that it does not know', () => {
	const listener = vi.fn();
	notices.on(['scene'], listener);
	server.latest.receive({ type: 'later', id: 1 });
	expect(listener).not.toHaveBeenCalled();
	expect(onReady).not.toHaveBeenCalled();
});

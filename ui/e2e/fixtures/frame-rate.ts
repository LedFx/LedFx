import type { Page, WebSocketRoute } from '@playwright/test';
import type { ServerMessages } from '../../src/lib/api/generated/live-messages';

type Measured = ServerMessages['virtual_diagnostics'];

/** Answers once a second how fast a light is: all is well but for what `answer` says. */
export function sendMeasured(socket: WebSocketRoute, id: number, answer: () => Partial<Measured>) {
	const well: Measured = {
		type: 'virtual_diagnostics',
		id,
		fps: 61,
		target_fps: 62,
		sends_frames: true,
		render_ms_average: 1,
		render_ms_min: 1,
		render_ms_max: 1,
		longest_gap_ms: 17,
		late_ms_average: 0,
		late_ms_max: 1,
		slow_lane: false,
		devices: []
	};
	return setInterval(() => socket.send(JSON.stringify({ ...well, ...answer() })), 1000);
}

/** Makes up how fast a light is, in the shape that LedFx sends. */
export async function measure(page: Page, answer: () => Partial<Measured>) {
	await page.routeWebSocket(/\/api\/v2\/websocket$/, (socket) => {
		const server = socket.connectToServer();
		let timer: ReturnType<typeof setInterval>;
		socket.onMessage((message) => {
			const { id, type } = JSON.parse(String(message)) as { id: number; type: string };
			if (type !== 'subscribe_virtual_diagnostics') return server.send(message);
			timer = sendMeasured(socket, id, answer);
		});
		socket.onClose(() => {
			clearInterval(timer);
			void server.close();
		});
	});
}

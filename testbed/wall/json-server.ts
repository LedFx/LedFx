import {
	createServer,
	type IncomingHttpHeaders,
	type RequestListener,
	type Server
} from 'node:http';
import { createServer as createSecureServer } from 'node:https';

export interface Asked {
	method: string;
	/** Without a slash at the end. */
	path: string;
	headers: IncomingHttpHeaders;
	/** Undefined: there was none, or it isn't JSON. */
	// eslint-disable-next-line @typescript-eslint/no-explicit-any -- each device says what it reads
	body: any;
}

export interface Answer {
	/** 200 if it isn't given. */
	status?: number;
	headers?: Record<string, string>;
	body?: unknown;
}

/**
 * Answers as a device does. Nothing: it has no such page.
 * at: the only address it listens to.
 */
export function serveJson(
	port: number,
	answer: (asked: Asked) => Answer | undefined,
	{ secure, at }: { secure?: { key: Buffer; cert: Buffer }; at?: string } = {}
): Server {
	const listener: RequestListener = (request, response) => {
		const { pathname } = new URL(request.url ?? '/', 'http://device');
		const pieces: Buffer[] = [];
		request.on('data', (piece) => pieces.push(piece));
		request.on('end', () => {
			const asked = {
				method: request.method ?? 'GET',
				path: pathname.replace(/\/$/, ''),
				headers: request.headers,
				body: read(Buffer.concat(pieces).toString())
			};
			const { status = 200, headers, body } = answer(asked) ?? { status: 404 };
			response.writeHead(status, { 'content-type': 'application/json', ...headers });
			response.end(body === undefined ? undefined : JSON.stringify(body));
		});
	};
	const server = secure ? createSecureServer(secure, listener) : createServer(listener);
	return server.listen(port, at);
}

function read(text: string): unknown {
	try {
		return JSON.parse(text);
	} catch {
		return undefined;
	}
}

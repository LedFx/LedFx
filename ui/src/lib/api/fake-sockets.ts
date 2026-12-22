// For tests: a server's side of the websockets that a connection opens.

export class FakeSocket {
	readyState = 0;
	sent: Record<string, unknown>[] = [];
	onopen?: () => void;
	onmessage?: (message: { data: unknown }) => void;
	onclose?: () => void;
	send(text: string) {
		this.sent.push(JSON.parse(text) as Record<string, unknown>);
	}
	close() {
		this.readyState = 3;
		this.onclose?.();
	}
	accept() {
		this.readyState = 1;
		this.onopen?.();
	}
	receive(message: object) {
		this.onmessage?.({ data: JSON.stringify(message) });
	}
}

export class FakeSockets {
	opened: FakeSocket[] = [];
	readonly url = 'ws://ledfx';
	open = (): WebSocket => {
		this.opened.push(new FakeSocket());
		return this.latest as unknown as WebSocket;
	};
	get latest(): FakeSocket {
		return this.opened.at(-1)!;
	}
}

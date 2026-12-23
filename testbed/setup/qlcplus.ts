// QLC+ 5's web API: https://docs.qlcplus.org/v5/advanced/web-interface

export class QlcPlus {
	#socket: WebSocket;

	private constructor(socket: WebSocket) {
		this.#socket = socket;
	}

	static connect(address: string): Promise<QlcPlus> {
		const socket = new WebSocket(`ws://${address}/qlcplusWS`);
		return new Promise((done, failed) => {
			socket.onopen = () => done(new QlcPlus(socket));
			socket.onerror = () => failed(new Error('QLC+ took no connection.'));
		});
	}

	/** The values of the first DMX channels, as the lamps get them. */
	dmxValues(count: number): Promise<number[]> {
		return new Promise((done) => {
			this.#socket.onmessage = ({ data }) => {
				const [, question, ...answer] = String(data).split('|');
				// It also tells what changes. An answer has four things for each channel, its value second.
				if (question === 'getChannelsValues') {
					done(answer.filter((_, i) => i % 4 === 1).map(Number));
				}
			};
			this.#socket.send(`QLC+API|getChannelsValues|1|1|${count}`);
		});
	}

	/** Moves a slider of its virtual console, or presses a button (255) and lets go of it (0). */
	set(widget: number, value: number): void {
		this.#socket.send(`${widget}|${value}`);
	}

	/** Presses a toggle button, which stays down until the next press. */
	press(widget: number): void {
		this.set(widget, 255);
	}

	close(): void {
		this.#socket.close();
	}
}

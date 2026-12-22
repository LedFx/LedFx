import { expect, test } from 'vitest';
import { latest } from './latest';

test('reads once more after calls that came during a read, and never in parallel', async () => {
	const finish: (() => void)[] = [];
	const read = latest(() => new Promise<void>((done) => finish.push(done)));
	const first = read();
	void read();
	void read();
	expect(finish).toHaveLength(1);
	finish[0]!();
	await Promise.resolve();
	await Promise.resolve();
	expect(finish).toHaveLength(2);
	finish[1]!();
	await first;
	void read();
	expect(finish).toHaveLength(3);
});

test('a failed read does not block the next one', async () => {
	let calls = 0;
	const read = latest(async () => {
		if (++calls === 1) throw new Error('no');
	});
	await expect(read()).rejects.toThrow('no');
	await read();
	expect(calls).toBe(2);
});

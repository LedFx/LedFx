import { expect, test, vi } from 'vitest';
import type { api } from '$lib/api/client';
import type { Topic } from '$lib/api/live';
import { readingAfter } from './changes';

type Calls = typeof api;

test('a change resolves with its answer once what it changed is read again', async () => {
	const events: string[] = [];
	const calls = {
		addVenue: async (name: string) => {
			events.push(`add ${name}`);
			return 'v1';
		},
		venues: async () => []
	} as unknown as Calls;
	const read = async (topics: readonly Topic[]) => void events.push(`read ${topics.join()}`);
	const wrapped = readingAfter(calls, { addVenue: ['venues'] }, read);

	expect(await wrapped.addVenue('Hall' as never, [] as never)).toBe('v1');
	expect(events).toEqual(['add Hall', 'read venues']);
	await wrapped.venues();
	expect(events).toHaveLength(2); // a read changes nothing
});

test('a refused change reads nothing, and is refused', async () => {
	const read = async () => {
		throw new Error('nothing should be read');
	};
	const calls = {
		addVenue: async () => {
			throw new Error('Taken');
		}
	} as unknown as Calls;
	await expect(
		readingAfter(calls, { addVenue: ['venues'] }, read).addVenue('Hall' as never, [] as never)
	).rejects.toThrow('Taken');
});

test('a removal resolves before its topic is read, so that its page can be left', async () => {
	const events: string[] = [];
	const calls = { removeVenue: async () => void events.push('remove') } as unknown as Calls;
	const read = async () => {
		await Promise.resolve();
		await Promise.resolve();
		await Promise.resolve();
		events.push('read');
	};
	await readingAfter(calls, { removeVenue: ['venues'] }, read).removeVenue('v1' as never);
	events.push('leave');
	await vi.waitFor(() => expect(events).toEqual(['remove', 'leave', 'read']));
});

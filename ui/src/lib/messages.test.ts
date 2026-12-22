import { expect, test } from 'vitest';
import messages from '../../messages/en.json';

const keys = Object.keys(messages).filter((key) => key !== '$schema');
const code = Object.values(
	import.meta.glob<string>(['/src/**/*.{svelte,ts}', '!/src/lib/{paraglide,api/generated}/**'], {
		query: '?raw',
		import: 'default',
		eager: true
	})
).join('\n');

test('every text is used', () => {
	const used = new Set([...code.matchAll(/\bm\.(\w+)/g)].map(([, key]) => key));
	expect(keys.filter((key) => !used.has(key))).toEqual([]);
});

test('they are in the order of the alphabet, so that two people rarely add one in the same place', () => {
	expect(keys).toEqual(keys.toSorted());
});

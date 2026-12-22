import { expect, test } from 'vitest';
import { AUTHORS, parseAuthors } from './authors';

test('reads who made LedFx, each once', () => {
	const people = parseAuthors(`Creator:

* \`Ada <https://example.org/ada>\`_

Developers:

* \`Grace (a.k.a. G) <https://example.org/grace>\`_

* \`grace <https://example.org/grace>\`

Special thanks to our \`community developers! <https://example.org/all>\`_`);
	expect(people).toEqual({
		creator: [{ name: 'Ada', url: 'https://example.org/ada' }],
		developers: [{ name: 'grace', url: 'https://example.org/grace' }]
	});
});

test('finds them in the AUTHORS.rst of this LedFx', () => {
	expect(AUTHORS.creator).toHaveLength(1);
	expect(AUTHORS.developers.length).toBeGreaterThan(3);
});

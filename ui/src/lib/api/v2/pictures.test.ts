import { beforeEach, expect, test, vi } from 'vitest';
import { v2 } from '../http';
import { addPicture, getPictures, namesakeOf, nameOfPicture, replacePicture } from './pictures';

vi.mock('../http');

const asset = (path: string, source = 'user') => ({
	src: source === 'user' ? path : `builtin://${path}`,
	path,
	source,
	animated: false,
	modified_at: '2026-12-22T10:00:00Z'
});
/** The forms that were sent. */
const sent = () =>
	vi.mocked(v2.POST).mock.calls.map((call) => {
		const { bodySerializer } = call[1] as never as { bodySerializer: () => FormData };
		const form = bodySerializer();
		return [form.get('path'), form.get('overwrite')];
	});
const file = new File(['x'], 'cat.gif');

beforeEach(() => {
	vi.mocked(v2.POST)
		.mockReset()
		.mockResolvedValue({ src: 'as LedFx has it' } as never);
	vi.mocked(v2.GET)
		.mockReset()
		.mockResolvedValue([
			asset('Cat.gif'),
			asset('skull.gif', 'builtin')
		] as never);
});

test('the list says which are your own', async () => {
	const pictures = await getPictures();
	expect(pictures.map(({ path, isMine }) => [path, isMine])).toEqual([
		['Cat.gif', true],
		['builtin://skull.gif', false]
	]);
});

test('a new picture is sent under its own name, and LedFx says what it became', async () => {
	await expect(addPicture(file)).resolves.toBe('as LedFx has it');
	expect(sent()).toEqual([['cat.gif', null]]);
});

test('one is replaced where it is', async () => {
	await replacePicture('Cat.gif', file);
	expect(sent()).toEqual([['Cat.gif', 'true']]);
});

test('finds the one of your own with the same name, whatever the capitals', async () => {
	const pictures = await getPictures();
	expect(namesakeOf(file, pictures)?.path).toBe('Cat.gif');
	expect(namesakeOf(new File(['x'], 'skull.gif'), pictures)).toBeUndefined();
});

test.each([
	['builtin://pixelart/dj_bird.gif', 'dj bird'],
	['party.PNG', 'party'],
	['https://example.org/pictures/moon-landing.webp?size=2', 'moon landing'],
	['C:\\Pictures\\cat.gif', 'cat'],
	['https://example.org/', 'example'],
	['v1.2 final', 'v1.2 final']
])('%s is called "%s"', (path, name) => {
	expect(nameOfPicture(path)).toBe(name);
});

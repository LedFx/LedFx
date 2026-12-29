import { beforeEach, expect, test, vi } from 'vitest';
import { v2 } from '../http';
import {
	addPicture,
	getPictures,
	isAt,
	isCover,
	namesakeOf,
	nameOfPicture,
	replacePicture
} from './pictures';

vi.mock('../http');

const asset = (path: string, source = 'user') => ({
	src: source === 'user' ? path : `builtin://${path}`,
	path,
	name: `The ${path}`,
	source,
	animated: false,
	modified_at: '2026-12-22T10:00:00Z',
	replaces: source === 'user' ? [] : ['builtin://old.gif']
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
		.mockResolvedValue([asset('Cat.gif'), asset('skull.gif', 'builtin')] as never);
});

test('the list says which are your own, under the names that LedFx gives', async () => {
	const pictures = await getPictures();
	expect(pictures.map(({ path, name, isMine }) => [path, name, isMine])).toEqual([
		['Cat.gif', 'The Cat.gif', true],
		['builtin://skull.gif', 'The skull.gif', false]
	]);
});

test('a setting with the name of an older picture shows the one in its place', async () => {
	const pictures = await getPictures();
	const at = (path: string) => pictures.find((each) => isAt(path, each))?.name;
	expect(at('builtin://old.gif')).toBe('The skull.gif');
	expect(at('builtin://skull.gif')).toBe('The skull.gif');
	expect(at('./ledfx_assets/gifs/old.gif')).toBe('The skull.gif');
	expect(at('/usr/lib/ledfx_assets/gifs/old.gif')).toBe('The skull.gif');
	expect(at('C:\\LedFx\\ledfx_assets\\gifs\\old.gif')).toBe('The skull.gif');
	expect(at('old.gif')).toBeUndefined();
	expect(at('photos/ledfx_assets/gifs/old.gif')).toBeUndefined();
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
	['party_mix #1.PNG', 'party_mix #1.PNG'],
	['icons/-_-.png', '-_-.png'],
	['C:\\Pictures\\cat.gif', 'cat.gif'],
	['https://example.org/pictures/moon%20landing.webp?size=2', 'moon landing.webp'],
	['https://example.org/100%.gif#top', '100%.gif'],
	['https://example.org/', 'example.org']
])('%s is called "%s"', (path, name) => {
	expect(nameOfPicture(path)).toBe(name);
});

test('the cover of the song is known by where LedFx keeps it', () => {
	for (const path of [
		'/config/assets/now_playing/now_playing.jpg',
		'D:\\LedFx\\assets\\now_playing\\now_playing.webp',
		'now_playing/now_playing.png'
	]) {
		expect(isCover(path), path).toBe(true);
	}
	for (const path of [
		'now_playing.jpg',
		'my_now_playing/now_playing.jpg',
		'https://example.com/now_playing/now_playing.jpg',
		''
	]) {
		expect(isCover(path), path).toBe(false);
	}
});

import { expect, test } from 'vitest';
import { readNowPlaying } from './now-playing';

const config = {
	gradient: { enabled: false, variant: 'led_punchy' as const, virtual_ids: null },
	track_text: { enabled: true, duration_s: 60, virtual_ids: [], preset_id: null },
	album_art: { enabled: true, duration_s: 10, virtual_ids: [] }
};
const nothing = {
	source: null,
	actions: [],
	track: null,
	artwork: null,
	gradient: null,
	updated_at: null,
	local_players: false
};
const track = {
	title: 'Steady Beat',
	artist: 'Test Bed',
	album: null,
	track_id: null,
	song_id: null,
	url: null,
	position_ms: null,
	duration_ms: null,
	is_playing: null
};

test('says nothing about what does not play', () => {
	expect(readNowPlaying({ ...nothing, config })).toEqual({
		track: undefined,
		cover: undefined,
		actions: [],
		gradients: {},
		uses: config,
		asksPlayers: false
	});
});

test('names a track by what its source knows', () => {
	const named = (known: object) =>
		readNowPlaying({ ...nothing, config, track: { ...track, ...known } }).track;
	expect(named({})).toMatchObject({ title: 'Steady Beat', about: 'Test Bed' });
	expect(named({ album: 'Generated' })?.about).toBe('Test Bed · Generated');
	expect(named({ title: null })).toMatchObject({ title: 'Test Bed', about: '' });
	expect(named({ title: null, artist: null })).toBeUndefined();
});

test('says where in the track it is, if its player does', () => {
	const read = (known: object) =>
		readNowPlaying({ ...nothing, config, track: { ...track, ...known } }).track;
	const readAt = expect.any(Number);
	expect(read({})).toMatchObject({ isPaused: false, progress: undefined });
	expect(read({ is_playing: false })).toMatchObject({ isPaused: true, progress: undefined });
	expect(read({ position_ms: 0, duration_ms: 90_000, is_playing: true })).toMatchObject({
		isPaused: false,
		progress: { position: 0, duration: 90_000, isPlaying: true, readAt }
	});
	expect(read({ position_ms: 5000 })?.progress).toEqual({
		position: 5000,
		duration: undefined,
		isPlaying: false,
		readAt
	});
});

test('asks for the picture again when the cover is another', () => {
	const artwork = {
		src: 'now playing/cover.jpg',
		content_type: null,
		width: null,
		height: null,
		gradients: null
	};
	const cover = (hash: string) =>
		readNowPlaying({ ...nothing, config, track, artwork: { ...artwork, hash } }).cover;
	expect(cover('a1')).toContain('/api/v2/images/thumbnail?src=now+playing%2Fcover.jpg');
	expect(cover('a1')).not.toBe(cover('b2'));
});

test('knows a song by its title, artist and length', () => {
	const read = (known: object) =>
		readNowPlaying({ ...nothing, config, track: { ...track, ...known } }).track;
	const song = { title: 'Steady Beat', artist: 'Test Bed', duration: 90_000 };
	expect(read({ duration_ms: 90_000 })?.song).toEqual(song);
	expect(read({ duration_ms: 90_000, artist: null })?.song).toBeUndefined();
	expect(read({ duration_ms: null })?.song).toBeUndefined(); // a radio station
	const song_id = '2JRo0gjbX4GrCqBYdRohoo';
	const url = `https://open.spotify.com/track/${song_id}`;
	const known = read({ duration_ms: 90_000, song_id, url });
	expect(known).toMatchObject({ song: { ...song, spotifyId: song_id }, spotifyUrl: url });
	expect(read({ url })?.spotifyUrl).toBeUndefined();
});

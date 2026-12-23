// What each ready-made effect looks like while it runs, recorded by scripts/effect-pictures.ts: all frames
// of a few seconds in one picture, one below the other.
const files = import.meta.glob<string>('./films/*.png', {
	eager: true,
	import: 'default',
	query: '?no-inline' // loaded with the page that shows them
});

/** By the id of the effect. */
export const FILMS = new Map(
	Object.entries(files).map(([path, url]) => [path.replace(/^.*\/|\.png$/g, ''), url])
);

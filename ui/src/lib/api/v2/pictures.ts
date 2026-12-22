// The pictures that LedFx has, for the effects that show one.
import { answer, v2 } from '../http';

export interface Picture {
	/** What a setting takes. */
	path: string;
	name: string;
	/** Added by someone. The others came with LedFx. */
	isMine: boolean;
	isMoving: boolean;
	/** Changes when another takes its place. */
	version: string;
}

/** What a picture is called: its file, without the folder and the ending. */
export function nameOfPicture(path: string): string {
	const file = path.split(/[?#]/)[0]!.split(/[\\/]/).filter(Boolean).at(-1) ?? path;
	return file.replace(/\.\w{2,4}$/, '').replace(/[_-]+/g, ' ');
}

/** A setting can hold the address of one instead: LedFx takes them, this page gives none. */
export const isFromWeb = (path: string) => /^https?:\/\//i.test(path);

export async function getPictures(): Promise<Picture[]> {
	const assets = await answer(v2.GET('/api/v2/assets'));
	return assets.map(({ src, source, animated, modified_at }) => ({
		path: src,
		name: nameOfPicture(src),
		isMine: source === 'user',
		isMoving: animated,
		version: modified_at
	}));
}

export interface AcceptedPictures {
	/** How the name of a file may end: ".gif". */
	endings: string[];
	megabytes: number;
}

export async function getAcceptedPictures(): Promise<AcceptedPictures> {
	const { extensions, max_size_bytes } = await answer(v2.GET('/api/v2/assets/accepted'));
	return { endings: extensions, megabytes: Math.floor(max_size_bytes / 1_000_000) };
}

/** One of your own that has the name of this file. Capitals don't tell two files apart everywhere. */
export const namesakeOf = (file: File, pictures: Picture[]) =>
	pictures.find(({ path, isMine }) => isMine && path.toLowerCase() === file.name.toLowerCase());

/** Gives what a setting takes. When the name is taken, LedFx gives it a free one. */
export async function addPicture(file: File): Promise<string> {
	return upload(file, file.name);
}

/** It changes for everything that uses it. */
export async function replacePicture(path: string, file: File): Promise<string> {
	return upload(file, path, true);
}

async function upload(file: File, path: string, overwrite = false): Promise<string> {
	const form = new FormData();
	form.append('path', path);
	form.append('file', file);
	if (overwrite) form.append('overwrite', 'true');
	const { src } = await answer(
		v2.POST('/api/v2/assets', { body: {} as never, bodySerializer: () => form })
	);
	return src;
}

export async function removePicture(path: string): Promise<void> {
	await answer(v2.DELETE('/api/v2/assets', { params: { query: { path } } }));
}

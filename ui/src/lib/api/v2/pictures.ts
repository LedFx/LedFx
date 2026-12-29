// The pictures that LedFx has, for the effects that show one.
import { answer, v2 } from '../http';
import type { CoverStyle } from '../types';
import { useOf, type Use } from './usage';

export interface Picture {
	/** What a setting takes. */
	path: string;
	/** For people. Of your own it is the file's. */
	name: string;
	/** Added by someone. The others came with LedFx. */
	isMine: boolean;
	isMoving: boolean;
	/** Changes when another takes its place. */
	version: string;
	/** What settings call it that were saved when LedFx had another in its place. */
	oldPaths: string[];
}

/** Whether it is what a setting with this path shows. */
export function isAt(path: string, picture: Picture): boolean {
	const src = withoutLedFxFolder(path);
	return picture.path === src || picture.oldPaths.includes(src);
}

/** Old configs name one of LedFx's own by its file: "./ledfx_assets/gifs/…" or the whole path of it. */
const withoutLedFxFolder = (path: string) =>
	path
		.replaceAll('\\', '/')
		.replace(/^(\.\/|(\/|[a-z]:\/)(.*\/)?)?ledfx_assets\/gifs\//i, 'builtin://');

/** What to call one that LedFx doesn't list: its file. Of an address, without what comes after it. */
export function nameOfPicture(path: string): string {
	const last = (from: string) => from.split(/[\\/]/).filter(Boolean).at(-1);
	if (!isFromWeb(path)) return last(path) ?? path;
	const file = last(path.split(/[?#]/)[0]!)!;
	try {
		return decodeURIComponent(file);
	} catch {
		return file; // a % that begins no character
	}
}

/** A setting can hold the address of one instead: LedFx takes them, this page gives none. */
export const isFromWeb = (path: string) => /^https?:\/\//i.test(path);

/**
 * The cover of the song that plays. An effect that shows it holds the path of the file on LedFx's
 * computer, which LedFx gives nobody: its picture is that of what plays now.
 */
export const isCover = (path: string) =>
	/(^|[\\/])now_playing[\\/]now_playing\.\w+$/i.test(path) && !isFromWeb(path);

export async function getPictures(): Promise<Picture[]> {
	const assets = await answer(v2.GET('/api/v2/assets'));
	return assets.map(({ src, name, source, animated, modified_at, replaces }) => ({
		path: src,
		name,
		isMine: source === 'user',
		isMoving: animated,
		version: modified_at,
		oldPaths: replaces
	}));
}

export interface AcceptedPictures {
	/** How the name of a file may end: ".gif". */
	endings: string[];
	bytes: number;
	megabytes: number;
}

export async function getAcceptedPictures(): Promise<AcceptedPictures> {
	const { extensions, max_size_bytes } = await answer(v2.GET('/api/v2/assets/accepted-types'));
	return {
		endings: extensions,
		bytes: max_size_bytes,
		megabytes: Math.floor(max_size_bytes / 1_000_000)
	};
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

/** What shows one of your own. LedFx removes it all the same. */
export async function getPictureUse(path: string): Promise<Use> {
	return useOf(await answer(v2.GET('/api/v2/assets/usage', { params: { query: { path } } })));
}

/** Gradients made of its colors, by their style. */
export async function getPictureGradients(path: string): Promise<Record<CoverStyle, string>> {
	return answer(v2.GET('/api/v2/images/gradients', { params: { query: { src: path } } }));
}

export async function removePicture(path: string): Promise<void> {
	await answer(v2.DELETE('/api/v2/assets', { params: { query: { path } } }));
}

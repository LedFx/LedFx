import source from '../../../AUTHORS.rst?raw';

export interface Author {
	name: string;
	url: string;
}

/** The people that LedFx's AUTHORS.rst names, by its headings. Someone who is in it twice counts once, by the later name. */
export function parseAuthors(rst: string): { creator: Author[]; developers: Author[] } {
	const [, creator = '', developers = ''] = rst.split(/^(?:Creator|Developers):$/m);
	const people = (part: string) => {
		const names = new Map(
			[...part.matchAll(/^\* `(.+?) <(https:.+?)>`/gm)].map(([, name, url]) => [url!, name!])
		);
		return [...names].map(([url, name]) => ({ name, url }));
	};
	return { creator: people(creator), developers: people(developers) };
}

export const AUTHORS = parseAuthors(source);

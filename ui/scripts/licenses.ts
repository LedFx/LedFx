// Whose work is in the page: static/licenses.json, which licenses-page.svelte shows.
import { globSync, readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import type { Plugin } from 'vite';
import type { PageLicense } from '../src/lib/page-license.ts';

/** Where Vite puts its own list (build.license), and this puts the whole one. */
export const LICENSES = 'static/licenses.json';

/** Of the packages whose code is in the scripts. */
interface OfVite {
	name: string;
	version: string;
	identifier?: string;
	text?: string;
}

const UI = join(import.meta.dirname, '..');
/** What was copied into src/, or made there by a package that isn't in the page itself. */
const IN_SRC = (): PageLicense[] => [
	ofPackage(join(UI, 'node_modules'), '@inlang/paraglide-js'),
	{
		name: 'shadcn-svelte',
		version: null,
		license: 'MIT',
		url: 'https://www.shadcn-svelte.com',
		text: readFileSync(join(UI, 'src/lib/components/ui/LICENSE.md'), 'utf8').trim()
	},
	{
		name: 'Simple Icons', // Spotify's mark, in spotify-link.svelte
		version: null,
		license: 'CC0-1.0',
		url: 'https://simpleicons.org',
		text: null
	}
];

const onNpm = (name: string, version: string) =>
	`https://www.npmjs.com/package/${name}/v/${version}`;

/** Some packages say it in their text only. */
const named = (license?: string, text?: string | null) =>
	license ?? (text && /^(The )?MIT License/i.test(text) ? 'MIT' : null);

function ofPackage(modules: string, name: string): PageLicense {
	const folder = join(modules, name);
	const { version, license } = JSON.parse(readFileSync(join(folder, 'package.json'), 'utf8'));
	const file = readdirSync(folder).find((each) => /^(licen[cs]e|copying)/i.test(each));
	const whole = file ? readFileSync(join(folder, file), 'utf8') : undefined;
	// Vite's goes on with those of the tools in it, which aren't in the page.
	const text = whole?.split('\n# Licenses of bundled dependencies')[0]!.trim() ?? null;
	return { name, version, license: named(license, text), url: onNpm(name, version), text };
}

/** The packages in the styles: Vite's list has only those in the scripts. */
const inStyles = (root: string) =>
	globSync('src/**/*.css', { cwd: root }).flatMap((path) =>
		[
			...readFileSync(join(root, path), 'utf8').matchAll(
				/@import\s+['"]((?:@[^/'"]+\/)?[^./'"][^/'"]*)/g
			)
		].map(([, name]) => name!)
	);

export function licenses(inSrc = IN_SRC): Plugin {
	let root: string;
	return {
		name: 'licenses',
		enforce: 'post',
		configResolved: (config) => {
			root = config.root;
		},
		writeBundle({ dir }, bundle) {
			const modules = join(root, 'node_modules');
			// What the tools that build the page add to it, such as "\0vite/modulepreload-polyfill.js".
			const ofTools = Object.values(bundle)
				.flatMap((file) => (file.type === 'chunk' ? file.moduleIds : []))
				.filter((id) => id.startsWith('\0'))
				.map((id) => id.slice(1).split('/')[0]!);
			const others = [...new Set([...inStyles(root), ...ofTools])].map((name) => {
				try {
					return ofPackage(modules, name);
				} catch {
					return this.error(`Whose work is "${name}"? scripts/licenses.ts has to know it.`);
				}
			});

			const path = join(dir!, LICENSES);
			const inScripts = (JSON.parse(readFileSync(path, 'utf8')) as OfVite[]).map(
				({ name, version, identifier, text }): PageLicense => ({
					name,
					version,
					license: named(identifier, text),
					url: onNpm(name, version),
					text: text ?? null
				})
			);
			// A package can be in the scripts and in the styles. The page lists each version once.
			const once = new Map(
				[...inScripts, ...others, ...inSrc()].map((each) => [`${each.name} ${each.version}`, each])
			);
			const all = [...once.values()].toSorted((a, b) => a.name.localeCompare(b.name, 'en'));
			writeFileSync(path, JSON.stringify(all));
		}
	};
}

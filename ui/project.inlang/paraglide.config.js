import { fileURLToPath } from 'node:url';

/** For the Vite plugin and the command line alike. @type {import('@inlang/paraglide-js').CompilerOptions} */
export default {
	outdir: fileURLToPath(new URL('../src/lib/paraglide', import.meta.url)),
	emitTsDeclarations: true,
	// One file per language instead of one per message: the tests and the dev server load it faster.
	outputStructure: 'locale-modules',
	// What the browser asks for. What somebody chose comes first: src/lib/language.ts. Paraglide's own
	// 'localStorage' would also keep a language that nobody chose.
	strategy: ['preferredLanguage', 'baseLocale']
};

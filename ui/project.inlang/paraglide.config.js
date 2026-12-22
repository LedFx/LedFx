import { fileURLToPath } from 'node:url';

/** For the Vite plugin and the command line alike. @type {import('@inlang/paraglide-js').CompilerOptions} */
export default {
	outdir: fileURLToPath(new URL('../src/lib/paraglide', import.meta.url)),
	emitTsDeclarations: true,
	// One file per language instead of one per message: the tests and the dev server load it faster.
	outputStructure: 'locale-modules',
	// With a second language: ['localStorage', 'preferredLanguage', 'baseLocale'].
	strategy: ['baseLocale']
};

import { fileURLToPath } from 'node:url';

/** For the Vite plugin and the command line alike. @type {import('@inlang/paraglide-js').CompilerOptions} */
export default {
	outdir: fileURLToPath(new URL('../src/lib/paraglide', import.meta.url)),
	emitTsDeclarations: true,
	// One file per language instead of one per message: the tests and the dev server load it faster.
	outputStructure: 'locale-modules',
	// What somebody chose in this browser, or else what the browser asks for.
	strategy: ['localStorage', 'preferredLanguage', 'baseLocale'],
	localStorageKey: 'ledfx-ui:language'
};

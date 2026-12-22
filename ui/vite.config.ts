/// <reference types="vitest/config" />
import tailwindcss from '@tailwindcss/vite';
import { paraglideVitePlugin } from '@inlang/paraglide-js';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import { appendFileSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig, type Plugin } from 'vite';

/**
 * LedFx's bundling tool (tools/update_frontend.py) reads asset-manifest.json to check that a build
 * is complete.
 */
function assetManifest(): Plugin {
	return {
		name: 'ledfx-asset-manifest',
		generateBundle(_, bundle) {
			const files = Object.fromEntries(
				Object.keys(bundle)
					.filter((name) => name !== 'index.html')
					.map((name) => [name, `/${name}`])
			);
			this.emitFile({
				type: 'asset',
				fileName: 'asset-manifest.json',
				source: JSON.stringify({ files }, null, 2)
			});
		}
	};
}

const here = (path: string) => fileURLToPath(new URL(path, import.meta.url));

/** Vite lists the packages whose code is in the scripts. These come in another way. */
const ALSO_IN_IT = {
	'@inlang/paraglide-js (MIT)': 'node_modules/@inlang/paraglide-js/LICENSE',
	'@fontsource-variable/geist (OFL-1.1)': 'node_modules/@fontsource-variable/geist/LICENSE',
	'shadcn-svelte (MIT)': 'src/lib/components/ui/LICENSE.md',
	'tailwindcss (MIT)': 'node_modules/tailwindcss/LICENSE',
	'tw-animate-css (MIT)': 'node_modules/tw-animate-css/LICENSE'
};
function otherLicenses(): Plugin {
	return {
		name: 'other-licenses',
		enforce: 'post',
		writeBundle({ dir }) {
			const texts = Object.entries(ALSO_IN_IT).map(
				([name, path]) => `\n## ${name}\n\n${readFileSync(path, 'utf8').trim()}\n`
			);
			appendFileSync(join(dir!, LICENSES), texts.join(''));
		}
	};
}
const LICENSES = 'static/licenses.txt';

const backend = process.env.LEDFX_URL;

/**
 * Searches of the network. The throwaway LedFx of "npm run dev" is on the
 * host's network, unlike the one of the tests, and must not take over somebody's LEDs.
 */
const SEARCHES = /^\/api\/(find_\w+|sendspin\/discover|v2\/discovery)\b/;
function noSearches(): Plugin {
	return {
		name: 'no-network-searches',
		configureServer({ middlewares }) {
			middlewares.use((request, response, next) => {
				if (!SEARCHES.test(request.url ?? '')) return next();
				const detail = 'The development server does not search the network.';
				response.writeHead(403, { 'content-type': 'application/problem+json' });
				response.end(JSON.stringify({ title: 'Forbidden', status: 403, detail }));
			});
		}
	};
}

export default defineConfig(({ mode }) => ({
	// Works in any folder: see src/lib/api/address.ts.
	base: './',
	plugins: [
		tailwindcss(),
		// From here, whichever folder Vite starts in.
		paraglideVitePlugin({ project: here('./project.inlang') }),
		svelte(),
		assetManifest(),
		otherLicenses(),
		noSearches()
	],
	resolve: {
		alias: { $lib: here('./src/lib') },
		// Vitest would otherwise load Svelte's server build.
		conditions: mode === 'test' ? ['browser'] : undefined
	},
	build: {
		// LedFx serves the package ledfx_frontend, and of it only fixed paths: /static is for us.
		outDir: 'dist/ledfx_frontend',
		assetsDir: 'static',
		// What the licences of the packages in it ask for. The about page links to it.
		license: { fileName: LICENSES },
		emptyOutDir: true
	},
	server: {
		// LedFx's logo and authors are in the folders around this one.
		fs: { allow: ['..'] },
		proxy: backend ? { '/api': { target: backend, ws: true } } : undefined
	},
	test: {
		environment: 'jsdom',
		include: ['src/**/*.test.ts', 'scripts/**/*.test.ts'],
		setupFiles: ['src/test-setup.ts']
	}
}));

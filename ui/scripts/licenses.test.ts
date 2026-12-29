import { spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { afterEach, beforeEach, expect, test } from 'vitest';

let root: string;
const put = (path: string, text: string) => {
	mkdirSync(dirname(join(root, path)), { recursive: true });
	writeFileSync(join(root, path), text);
};
const install = (name: string, files: Record<string, string>) => {
	const about = { name, version: '1.2.3', type: 'module', main: 'index.js', style: 'index.css' };
	put(`node_modules/${name}/package.json`, JSON.stringify(about));
	put(`node_modules/${name}/LICENSE`, `MIT License\n\nCopyright ${name}`);
	for (const [path, text] of Object.entries(files)) put(`node_modules/${name}/${path}`, text);
};

beforeEach(() => {
	root = mkdtempSync(join(tmpdir(), 'licenses-'));
	put('index.html', '<script type="module" src="/src/main.js"></script>');
});
afterEach(() => rmSync(root, { recursive: true }));

/** In a process of its own: Vite can't build within Vitest. */
function build(plugins = '') {
	const plugin = pathToFileURL(join(import.meta.dirname, 'licenses.ts')).href;
	put(
		'vite.config.mjs',
		`import { LICENSES, licenses } from ${JSON.stringify(plugin)};
		export default {
			plugins: [${plugins} licenses(() => [])],
			build: { license: { fileName: LICENSES }, modulePreload: false }
		};`
	);
	const vite = join(import.meta.dirname, '../node_modules/vite/bin/vite.js');
	const { status, stderr } = spawnSync(process.execPath, [vite, 'build', root], {
		encoding: 'utf8'
	});
	return { status, stderr };
}

test('whatever is packed into the page is in the list', () => {
	// It has a style of its own too, and is in the list once.
	const both = { 'index.js': 'export default "from a script";', 'index.css': 'b { color: red; }' };
	install('a-script', both);
	install('@a/style', { 'index.css': 'p { color: red; }' });
	install('not-used', { 'index.js': '' });
	put('src/main.js', "import text from 'a-script';\nimport './app.css';\nconsole.log(text);");
	put('src/app.css', "@import '@a/style';\n@import 'a-script';");

	expect(build()).toEqual({ status: 0, stderr: '' });
	const list = JSON.parse(readFileSync(join(root, 'dist/static/licenses.json'), 'utf8'));
	expect(list).toEqual(
		['@a/style', 'a-script'].map((name) => ({
			name,
			version: '1.2.3',
			license: 'MIT',
			url: `https://www.npmjs.com/package/${name}/v/1.2.3`,
			text: `MIT License\n\nCopyright ${name}`
		}))
	);
});

test('a page with code from nobody knows where is not built', () => {
	put('src/main.js', "import text from 'virtual:text';\nconsole.log(text);");
	const { status, stderr } = build(`{
		resolveId: (id) => (id === 'virtual:text' ? '\\0unknown-tool/text.js' : undefined),
		load: (id) => (id === '\\0unknown-tool/text.js' ? 'export default "text";' : undefined),
		name: 'adds'
	},`);
	expect(status).not.toBe(0);
	expect(stderr).toContain('Whose work is "unknown-tool"?');
});

// Builds the page with a made-up language beside English, "[Sáve]" for "Save", and puts what LedFx
// says into it too. What then shows without the marks can't be translated. Nobody else gets that page.
import { execFile } from 'node:child_process';
import { mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { promisify } from 'node:util';

export const TEST_LANGUAGE = 'en-XA';
const ui = resolve(import.meta.dirname, '..');
const ACCENTS: Record<string, string> = { a: 'á', e: 'é', i: 'í', o: 'ó', u: 'ú' };

/** Leaves the names of values and tags as they are. */
const madeUp = (text: string) =>
	`[${text.replace(/\{[^}]*\}|[aeiou]/g, (part) => ACCENTS[part] ?? part)}]`;

type Message = string | { match: Record<string, string> }[];
type Messages = Record<string, Message>;
function translated(message: Message): Message {
	if (typeof message === 'string') return madeUp(message);
	return message.map((each) => ({
		...each,
		match: Object.fromEntries(
			Object.entries(each.match).map(([when, text]) => [when, madeUp(text)])
		)
	}));
}

const allTranslated = ({ $schema, ...messages }: Messages) => ({
	$schema,
	...Object.fromEntries(Object.entries(messages).map(([key, text]) => [key, translated(text)]))
});

/** Gives the folders of the page and of LedFx's texts, for a LedFx to start with. */
export async function buildTestLanguage() {
	const dir = join(ui, '.test-language');
	rmSync(dir, { recursive: true, force: true });
	for (const each of ['project.inlang', 'messages', 'ledfx'])
		mkdirSync(join(dir, each), { recursive: true });
	const read = (path: string) => JSON.parse(readFileSync(join(ui, path), 'utf8'));
	const save = (path: string, content: object) =>
		writeFileSync(join(dir, path), JSON.stringify(content));

	const messages: Messages = read('messages/en.json');
	save('messages/en.json', messages);
	save(`messages/${TEST_LANGUAGE}.json`, allTranslated(messages));
	save(`ledfx/${TEST_LANGUAGE}.json`, allTranslated(read('../ledfx/translations/en.json')));
	const settings = read('project.inlang/settings.json');
	save('project.inlang/settings.json', {
		...settings,
		locales: ['en', TEST_LANGUAGE],
		modules: settings.modules.map((path: string) => path.replace('./', '../'))
	});
	// The same, with its folder below this one.
	const config = readFileSync(join(ui, 'project.inlang/paraglide.config.js'), 'utf8');
	writeFileSync(
		join(dir, 'project.inlang/paraglide.config.js'),
		config.replace('../src/lib/paraglide', '../paraglide')
	);

	await promisify(execFile)('npx', ['vite', 'build', '--logLevel', 'warn'], {
		cwd: ui,
		env: { ...process.env, TEST_LANGUAGE: dir }
	});
	return { page: join(dir, 'page'), languages: join(dir, 'ledfx') };
}

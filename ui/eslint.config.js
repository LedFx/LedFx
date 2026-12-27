import js from '@eslint/js';
import svelte from 'eslint-plugin-svelte';
import { defineConfig, globalIgnores } from 'eslint/config';
import globals from 'globals';
import ts from 'typescript-eslint';
import svelteConfig from './svelte.config.js';

/** What people read is in messages/en.json, as whole sentences. */
const message = 'Texts belong in messages/en.json: use m.…() from $lib/paraglide/messages.js.';
const WORD = '/[A-Za-z]{2}/';
const READ =
	'/^(title|label|aria-label|placeholder|alt|summary|description|about|nothing|action|heading|hint|empty)$/';
const looseTexts = [
	`SvelteElement > SvelteText[value=${WORD}]`,
	`SvelteIfBlock > SvelteText[value=${WORD}]`,
	`SvelteElseBlock > SvelteText[value=${WORD}]`,
	`SvelteEachBlock > SvelteText[value=${WORD}]`,
	`SvelteSnippetBlock > SvelteText[value=${WORD}]`,
	`SvelteAttribute[key.name=${READ}] > SvelteLiteral[value=${WORD}]`,
	// "{count} lights" in a string, and 's' for several, are sentences put together from parts.
	`SvelteMustacheTag TemplateElement[value.raw=/[A-Za-z]{2,} [a-z]/]`
].map((selector) => ({ selector, message }));
/** In code: what starts like a sentence. An Error is for developers, unless it is an ApiError. */
const looseSentences = [
	':not(NewExpression[callee.name="Error"]) > Literal[value=/^[A-Z][a-z’\']+ .*[a-z]/]',
	':not(NewExpression[callee.name="Error"]) > TemplateLiteral > TemplateElement[value.raw=/^[A-Z][A-Za-z’\']+ /]'
].map((selector) => ({ selector, message }));

export default defineConfig(
	globalIgnores([
		'dist/',
		'src/lib/api/generated/',
		'src/lib/components/ui/',
		'src/lib/paraglide/',
		'playwright-report/',
		'test-results/',
		'.test-language/'
	]),
	js.configs.recommended,
	ts.configs.recommended,
	svelte.configs.recommended,
	{
		languageOptions: { globals: { ...globals.browser, ...globals.node } },
		rules: {
			'no-undef': 'off', // TypeScript's job
			// Routes are hashes, made by href(). There is no SvelteKit to resolve them.
			'svelte/no-navigation-without-resolve': 'off'
		}
	},
	{
		// A change made beside the store would show only when LedFx's notice comes (src/lib/state/changes.ts).
		files: ['src/**/*.svelte'],
		rules: {
			'no-restricted-imports': [
				'error',
				{ paths: [{ name: '$lib/api/client', message: 'Use ledfx.api, from useLedFx().' }] }
			]
		}
	},
	{
		files: ['src/**/*.svelte'],
		rules: {
			'no-restricted-syntax': ['error', ...looseTexts, ...looseSentences]
		}
	},
	{
		files: ['src/**/*.ts'],
		ignores: ['**/*.test.ts'],
		rules: { 'no-restricted-syntax': ['error', ...looseSentences] }
	},
	{ files: ['public/*.js'], languageOptions: { globals: globals.serviceworker } },
	{
		files: ['**/*.svelte', '**/*.svelte.ts'],
		languageOptions: {
			parserOptions: {
				parser: ts.parser,
				extraFileExtensions: ['.svelte'],
				// ESLint's cache notes the settings it belongs to, and can't write down a function.
				svelteConfig: { ...svelteConfig, toJSON: () => String(svelteConfig.compilerOptions.runes) }
			}
		}
	}
);

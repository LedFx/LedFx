import { expect, test } from 'vitest';
import { ApiError } from './errors';

test('names each refused setting', () => {
	const error = ApiError.fromAnswer(422, {
		type: 'urn:ledfx:problem:validation',
		title: 'Validation failed',
		status: 422,
		detail: '1 invalid value(s)',
		instance: 'req-1',
		errors: [{ loc: ['body', 'config', 'speed'], msg: 'Too fast', type: 'less_than_equal' }]
	});
	expect(error.fields).toEqual({ speed: 'Too fast' });
	expect(error.message).toBe('Too fast');
	expect(error.errors.map(({ loc }) => loc)).toEqual([['body', 'config', 'speed']]);
});

test('names a setting that is no part of anything, and one that is a list', () => {
	const { fields } = ApiError.fromAnswer(422, {
		type: 'urn:ledfx:problem:validation',
		title: 'Validation failed',
		status: 422,
		detail: 'Two',
		instance: 'req-1',
		errors: [
			{ loc: ['body', 'server_url'], msg: 'No address', type: 'validation' },
			{ loc: ['body', 'melbanks', 'max_frequencies', 0], msg: 'Too low', type: 'validation' }
		]
	});
	expect(fields).toEqual({ server_url: 'No address', max_frequencies: 'Too low' });
});

test('says which segment was refused', () => {
	const { fields } = ApiError.fromAnswer(422, {
		type: 'urn:ledfx:problem:validation',
		title: 'Validation failed',
		status: 422,
		detail: 'Too long',
		instance: 'req-1',
		errors: [{ loc: ['body', 'segments', 2, 'end'], msg: 'Too long', type: 'validation' }]
	});
	expect(fields).toEqual({ 'segments.2': 'Too long' });
});

test('an answer that is no problem document still says something', () => {
	expect(ApiError.fromAnswer(502, '<html>').message).toContain('502');
});

const refusal = (
	status: number,
	detail: string,
	errors: { loc: (string | number)[]; msg: string }[]
) =>
	ApiError.fromAnswer(status, {
		type: 'urn:ledfx:problem:validation',
		title: 'Validation failed',
		status,
		detail,
		instance: 'req-1',
		errors: errors.map((error) => ({ ...error, type: 'validation' }))
	});

test('says the reasons rather than how many there are, each once', () => {
	const error = refusal(422, '3 invalid value(s)', [
		{ loc: ['body', 'a'], msg: 'Too low.' },
		{ loc: ['body', 'b'], msg: 'Too high' },
		{ loc: ['body', 'c'], msg: 'Too low.' }
	]);
	expect(error.message).toBe('Too low. Too high.');
	const gone = [{ loc: [], msg: "Scene 'a' not found" }];
	expect(refusal(404, 'Scenes not found', gone).message).toBe('Scenes not found');
});

test('gives each reason the name that the caller has for the setting', () => {
	const error = refusal(422, '4 invalid value(s)', [
		{ loc: ['body', 'default_duration_ms'], msg: 'A' },
		{ loc: ['body', 'timing', 'jitter', 'factor_min'], msg: 'B' },
		{ loc: ['body', 'items', 2, 'duration_ms'], msg: 'C' },
		{ loc: ['body', 'config', 'speed'], msg: 'D' }
	]).renamed({
		default_duration_ms: 'seconds',
		'timing.jitter.factor_min': 'shortest',
		'items.*': 'items.*'
	});
	expect(error.fields).toEqual({ seconds: 'A', shortest: 'B', 'items.2': 'C', speed: 'D' });
	expect(error.errors[0]?.loc).toEqual(['body', 'default_duration_ms']);
});

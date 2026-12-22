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
	expect(error.message).toBe('1 invalid value(s)');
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

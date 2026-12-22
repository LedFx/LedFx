import { expect, test } from 'vitest';
import { parseFields } from './fields';
import { colorsOf } from './look';

const fields = parseFields({
	properties: {
		speed: { type: 'number', default: 1 },
		color: { type: 'string', format: 'color', default: '#FF0000' },
		background: { type: 'string', format: 'color', default: '#000000' }
	}
});
const withGradient = parseFields({
	properties: {
		gradient: { type: 'string', format: 'gradient', default: 'linear-gradient(90deg, red, blue)' },
		color: { type: 'string', format: 'color', default: '#ffffff' }
	}
});

test('shows the gradient, or else the colours without the black ones', () => {
	expect(colorsOf(withGradient, { gradient: 'Dancefloor' })).toEqual({ gradient: 'Dancefloor' });
	expect(colorsOf(fields, { color: '#00ff00' })).toEqual({ colors: ['#00ff00'] });
	expect(colorsOf(fields, { color: '#000000' })).toBeUndefined();
	expect(colorsOf(parseFields({ properties: { speed: { type: 'number' } } }), {})).toBeUndefined();
});

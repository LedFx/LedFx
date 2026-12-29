import { expect, test } from 'vitest';
import { howInstalled, reportUrl } from './problem-report';

test.each([
	['windows_setup', false, 'With the Windows setup'],
	['docker', true, 'With Docker'],
	['python_package', false, 'As a Python package, such as with pip'],
	['python_package', true, 'As a Python package, such as with pip, in a container']
] as const)('%s, in a container: %s, is "%s"', (installation, container, says) => {
	expect(howInstalled({ container }, { installation })).toBe(says);
});

test('nothing is said about it before LedFx has', () => {
	expect(howInstalled({ container: true }, null)).toBeUndefined();
	const address = new URL(
		reportUrl({ version: '3.0.0', system: 'Windows-11', install: undefined })
	);
	expect([...address.searchParams.keys()]).toEqual(['template', 'version', 'system']);
});

test('the form gets every character as it is', () => {
	const about = {
		version: '3.0.0rc1, not a release',
		system: 'Linux-6.6.74+rpt-rpi #1 50% & "é"?=x;/\\',
		install: 'With uv'
	};
	const address = new URL(reportUrl(about));
	expect(address.origin + address.pathname).toBe('https://github.com/LedFx/LedFx/issues/new');
	expect(Object.fromEntries(address.searchParams)).toEqual({
		template: 'bug_report.yml',
		...about
	});
});

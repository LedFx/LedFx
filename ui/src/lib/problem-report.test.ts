import { expect, test } from 'vitest';
import { knownOf, reportUrl } from './problem-report';
import { m } from '$lib/paraglide/messages.js';

const system = { version: '3.0.0', is_release: true, platform: 'Windows-11', container: false };

test.each([
	['windows_setup', false, m.installed_windows_setup()],
	['docker', true, m.installed_docker()],
	['python_package', false, m.installed_python()],
	['python_package', true, m.installed_in_container({ how: m.installed_python() })]
] as const)('%s, in a container: %s', (installation, container, install) => {
	const known = knownOf({ ...system, container }, { installation });
	expect(known).toEqual({ version: '3.0.0', system: 'Windows-11', install });
});

test('nothing is said about the installation before LedFx has', () => {
	const address = new URL(reportUrl(knownOf(system, null)));
	expect([...address.searchParams.keys()]).toEqual(['template', 'version', 'system']);
});

test('the form gets every character as it is', () => {
	const platform = 'Linux-6.6.74+rpt-rpi #1 50% & "é"?=x;/\\';
	const known = knownOf({ ...system, is_release: false, platform }, { installation: 'uv_tool' });
	const address = new URL(reportUrl(known));
	expect(address.origin + address.pathname).toBe('https://github.com/LedFx/LedFx/issues/new');
	expect(Object.fromEntries(address.searchParams)).toEqual({
		template: 'bug_report.yml',
		version: m.about_version_unreleased({ version: '3.0.0' }),
		system: platform,
		install: m.installed_uv()
	});
});

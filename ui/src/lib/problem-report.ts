// What a report about a problem needs to say about this LedFx, and the form on GitHub for it.
import type { System, Updates } from '$lib/api/types';
import { m } from '$lib/paraglide/messages.js';

const HOW: Record<Updates['installation'], () => string> = {
	windows_setup: m.installed_windows_setup,
	windows_zip: m.installed_windows_zip,
	mac_app: m.installed_mac_app,
	docker: m.installed_docker,
	home_assistant: m.installed_home_assistant,
	uv_tool: m.installed_uv,
	python_package: m.installed_python,
	source: m.installed_source
};

/** What the form asks about this LedFx. The names are ids in .github/ISSUE_TEMPLATE/bug_report.yml. */
interface Known {
	version: string;
	system: string;
	/** Undefined until LedFx has said it. */
	install?: string;
}

export function knownOf(
	system: Pick<System, 'container' | 'is_release' | 'platform' | 'version'>,
	updates: Pick<Updates, 'installation'> | null
): Known {
	const { version } = system;
	return {
		version: system.is_release ? version : m.about_version_unreleased({ version }),
		system: system.platform,
		install: updates ? howInstalled(system.container, updates.installation) : undefined
	};
}

function howInstalled(inContainer: boolean, installation: Updates['installation']): string {
	const how = HOW[installation]();
	// Those two always run in one.
	const says = installation === 'docker' || installation === 'home_assistant';
	return inContainer && !says ? m.installed_in_container({ how }) : how;
}

/**
 * The form with these fields filled in. GitHub gets them on the click already, so there is nothing
 * in it that names anybody or anything.
 */
export function reportUrl(known: Known): string {
	const address = new URL('https://github.com/LedFx/LedFx/issues/new?template=bug_report.yml');
	for (const [field, value] of Object.entries(known)) {
		if (value) address.searchParams.set(field, value);
	}
	return address.href;
}

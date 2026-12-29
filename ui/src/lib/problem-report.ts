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

/** How this LedFx was installed. Undefined until LedFx has said it. */
export function howInstalled(
	{ container }: Pick<System, 'container'>,
	updates: Pick<Updates, 'installation'> | null
): string | undefined {
	if (!updates) return undefined;
	const { installation } = updates;
	const how = HOW[installation]();
	// Those two always run in one.
	const says = installation === 'docker' || installation === 'home_assistant';
	return container && !says ? m.installed_in_container({ how }) : how;
}

/**
 * The form with these fields filled in: ids in .github/ISSUE_TEMPLATE/bug_report.yml. GitHub gets
 * them on the click already, so there is nothing in it that names anybody or anything.
 */
export function reportUrl(about: { version: string; system: string; install?: string }): string {
	const address = new URL('https://github.com/LedFx/LedFx/issues/new?template=bug_report.yml');
	for (const [field, value] of Object.entries(about)) {
		if (value) address.searchParams.set(field, value);
	}
	return address.href;
}

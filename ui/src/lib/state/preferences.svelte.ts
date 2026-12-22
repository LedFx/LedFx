// What this browser remembers. No ids: LedFx's migration to opaque ids can't rewrite them here.
const PAUSED = 'ledfx-ui:previews-paused';
const CRASH_REPORTS_CLOSED = 'ledfx-ui:crash-reports-closed';

class Preferences {
	/** Effects can flash. Whoever asked their system for less motion starts with still pictures. */
	previewsPaused = $state(
		read(PAUSED) ?? window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false
	);

	togglePreviews(): void {
		this.previewsPaused = !this.previewsPaused;
		write(PAUSED, this.previewsPaused);
	}

	/** The question about crash reports was closed without an answer. */
	crashReportsClosed = $state(read(CRASH_REPORTS_CLOSED) ?? false);

	closeCrashReports(): void {
		this.crashReportsClosed = true;
		write(CRASH_REPORTS_CLOSED, true);
	}
}

function write(key: string, value: boolean): void {
	try {
		localStorage.setItem(key, String(value));
	} catch {
		// Storage is off: it holds until the page closes.
	}
}

function read(key: string): boolean | undefined {
	try {
		const value = localStorage.getItem(key);
		return value === null ? undefined : value === 'true';
	} catch {
		return undefined;
	}
}

export const preferences = new Preferences();

// What this browser remembers. No ids: LedFx's migration to opaque ids can't rewrite them here.
import { readStored, store } from '$lib/stored';

const PAUSED = 'ledfx-ui:previews-paused';
const CRASH_REPORTS_CLOSED = 'ledfx-ui:crash-reports-closed';
const FIRST_STEPS_CLOSED = 'ledfx-ui:first-steps-closed';
const CLOSED_UPDATE = 'ledfx-ui:closed-update';
const READ_INSTALL = 'ledfx-ui:read-install';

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

	firstStepsClosed = $state(read(FIRST_STEPS_CLOSED) ?? false);

	closeFirstSteps(): void {
		this.firstStepsClosed = true;
		write(FIRST_STEPS_CLOSED, true);
	}

	/** The newer version that somebody has seen, and wants no box about. */
	closedUpdate = $state(readStored(CLOSED_UPDATE));

	closeUpdate(version: string): void {
		this.closedUpdate = version;
		store(CLOSED_UPDATE, version);
	}

	/** When the update began of which somebody has read how it went. */
	readInstall = $state(readStored(READ_INSTALL));

	markInstallRead(startedAt: string): void {
		this.readInstall = startedAt;
		store(READ_INSTALL, startedAt);
	}
}

const write = (key: string, value: boolean) => store(key, String(value));

function read(key: string): boolean | undefined {
	const value = readStored(key);
	return value === null ? undefined : value === 'true';
}

export const preferences = new Preferences();

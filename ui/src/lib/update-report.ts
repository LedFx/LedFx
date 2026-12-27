// What an update of LedFx changed, in words.
import type { UpdateReport, VirtualId } from '$lib/api/types';
import { m } from '$lib/paraglide/messages.js';

export interface Finding {
	text: string;
	/** The light where it can be put right. */
	light?: VirtualId;
}

type Entry = UpdateReport['removed'][number] & { value?: string | null };

/** Settings of LedFx itself, which are no thing: only their path says which. */
const SETTINGS: Record<string, () => string> = {
	startup_scene_id: m.update_report_startup_scene,
	startup_playlist_id: m.update_report_startup_playlist,
	silence_scene: m.update_report_silence_scene,
	now_playing: m.update_report_now_playing
};

/** nameOf: what something is called by now. The report has what it was called when it was read. */
export function findingsOf(
	{ renamed, removed, kept }: UpdateReport,
	nameOf: (id: string) => string | undefined
): Finding[] {
	function finding(entry: Entry, stays: boolean): Finding {
		const { code, thing, missing, path, reason, value } = entry;
		const name = thing && ((thing.id && nameOf(thing.id)) || thing.name);
		const subject = !thing
			? (SETTINGS[path.split('.')[0]!] ?? m.update_report_something)()
			: name
				? m.update_report_thing({ kind: thing.kind, name })
				: m.update_report_unnamed({ kind: thing.kind });
		const light =
			thing?.kind === 'virtual' && thing.id && name ? (thing.id as VirtualId) : undefined;
		switch (code) {
			case 'missing_reference': {
				const inputs = { subject, missing: missing ?? 'thing' };
				return stays
					? { text: m.update_report_uses_missing(inputs), light }
					: { text: m.update_report_used_missing(inputs) };
			}
			case 'became_gap':
				return { text: m.update_report_became_gap({ subject }), light };
			case 'became_device':
				return { text: m.update_report_became_device({ subject }), light };
			case 'gap_device':
				return { text: m.update_report_gap_device({ subject }) };
			case 'second_own_virtual':
				return { text: m.update_report_second_own_light({ subject }), light };
			case 'equal_gradient':
				return {
					text: value
						? m.update_report_same_gradient({ subject, name: value })
						: m.update_report_another_gradient({ subject })
				};
			case 'dark_when_a_light_stops':
				return { text: m.update_report_dark_when_a_light_stops() };
			default:
				return { text: m.update_report_other({ subject, reason }), light };
		}
	}

	const findings: Finding[] = [
		...renamed.map(({ kind, from, to }) => ({
			text: m.update_report_renamed({ kind, from, to })
		})),
		...kept.map((entry) => finding(entry, true)),
		...removed.map((entry) => finding(entry, false))
	];
	// A scene with three lights that are gone says so once.
	return [...new Map(findings.map((each) => [each.text, each])).values()];
}

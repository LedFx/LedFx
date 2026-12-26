// What starts what in QLC+.
import type { Happening } from '$lib/happenings';
import type { QlcValue } from '$lib/qlc';
import { m } from '$lib/paraglide/messages.js';
import { ApiError } from '../errors';
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { IntegrationId } from '../types';

type Listener = components['schemas']['ListenerCreate'];
/** Something that a link can start from, with what it can be narrowed to. */
export type QlcEvent = components['schemas']['ListenerEventType'];

export interface QlcWidget {
	id: string;
	name: string;
	kind: components['schemas']['Widget']['type'];
	/** Only a button that flashes while it is held. To any other that is a press as well. */
	canLetGo: boolean;
}

/** What QLC+ gets when something happens in LedFx. */
export interface QlcLink {
	id: string;
	when: Happening;
	active: boolean;
	values: Record<QlcWidget['id'], QlcValue>;
}
/** One that isn't stored yet has no id. */
export type QlcLinkDraft = Pick<QlcLink, 'when' | 'values'> & { id?: string };

const LISTENERS = '/api/v2/integrations/{integration_id}/listeners';
const LISTENER = '/api/v2/integrations/{integration_id}/listeners/{listener_id}';
const NAMES = {
	button: m.qlc_widget_button,
	slider: m.qlc_widget_slider,
	audio_triggers: m.qlc_widget_audio_triggers
};

const at = (integration_id: IntegrationId) => ({ params: { path: { integration_id } } });
const atLink = (integration_id: IntegrationId, listener_id: string) => ({
	params: { path: { integration_id, listener_id } }
});

/** There are none while QLC+ isn't connected. */
export async function getQlcWidgets(id: IntegrationId): Promise<QlcWidget[]> {
	try {
		const widgets = await answer(v2.GET('/api/v2/integrations/{integration_id}/widgets', at(id)));
		return widgets.map(({ id, name, type, actions }) => ({
			id,
			name: name || NAMES[type](),
			kind: type,
			canLetGo: actions.includes('release')
		}));
	} catch (error) {
		if (error instanceof ApiError && error.status === 409) return [];
		throw error;
	}
}

/** With the scenes and effects that there are now. */
export async function getQlcEvents(id: IntegrationId): Promise<QlcEvent[]> {
	return answer(v2.GET('/api/v2/integrations/{integration_id}/event-types', at(id)));
}

export async function getQlcLinks(id: IntegrationId): Promise<QlcLink[]> {
	return (await answer(v2.GET(LISTENERS, at(id)))).map(
		({ id, event_type, filters, active, values }) => ({
			id,
			when: {
				event: event_type,
				filter: Object.fromEntries(filters.map(({ name, value }) => [name, value]))
			},
			active,
			values: valuesOf(values)
		})
	);
}

type Sent = Pick<components['schemas']['ShownWidgetValue'], 'widget_id' | 'value' | 'action'>;
/** One of the two is null, which is never a level of 0. */
export const valuesOf = (sent: Sent[]): QlcLink['values'] =>
	Object.fromEntries(sent.map(({ widget_id, value, action }) => [widget_id, (action ?? value)!]));
export const sentOf = (values: QlcLink['values']): Sent[] =>
	Object.entries(values).map(([widget_id, value]) =>
		typeof value === 'number'
			? { widget_id, value, action: null }
			: { widget_id, value: null, action: value }
	);

/** Adds a link, or with its id changes it. */
export async function saveQlcLink(
	id: IntegrationId,
	{ id: link, when, values }: QlcLinkDraft
): Promise<void> {
	const body = {
		event_type: when.event,
		filters: Object.entries(when.filter).map(([name, value]) => ({ name, value })),
		values: sentOf(values)
	} as Listener; // the events and filters are those that LedFx offered
	if (link === undefined) await answer(v2.POST(LISTENERS, { ...at(id), body }));
	else await answer(v2.PATCH(LISTENER, { ...atLink(id, link), body }));
}

export async function setQlcLinkActive(
	id: IntegrationId,
	link: string,
	active: boolean
): Promise<void> {
	await answer(v2.PATCH(LISTENER, { ...atLink(id, link), body: { active } }));
}

export async function removeQlcLink(id: IntegrationId, link: string): Promise<void> {
	await answer(v2.DELETE(LISTENER, atLink(id, link)));
}

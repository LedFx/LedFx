import type { components } from '../generated/v2';

/** A stored device or integration that LedFx can't use: it lacks the type, or can't read the settings. */
export type NotLoaded = components['schemas']['DeviceNotLoaded' | 'IntegrationNotLoaded'];

export const loaded = <Shown extends object>(item: Shown | NotLoaded): Shown | undefined =>
	'available' in item && item.available === false ? undefined : (item as Shown);

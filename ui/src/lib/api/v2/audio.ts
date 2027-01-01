// Sound: where it comes from, and whether LedFx hears it.
import { m } from '$lib/paraglide/messages.js';
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import { updateConfig } from './config';

type Listed = components['schemas']['AudioDevice'];
export type AudioInput = Listed & {
	/** What lists it: the computer's sound system, or the kind of server. */
	system: string;
};

export interface Audio {
	/** With the chosen one, also when it isn't there now. */
	inputs: AudioInput[];
	chosen?: AudioInput;
	/** What is wrong with the chosen one. */
	reason?: string;
	/** Why LedFx finds the beat in another way than chosen. */
	beatReason?: string;
	/** Whether LedFx hears sound, or can't listen. None until it is read. */
	state?: components['schemas']['AudioDevices']['state'];
}

const systemOf = ({ kind, host_api }: Listed): string => {
	if (kind === 'web') return m.audio_system_browser();
	if (kind === 'sendspin') return 'Sendspin';
	if (kind === 'snapcast') return 'Snapcast';
	return host_api ?? '';
};

export async function getAudio(): Promise<Audio> {
	return readAudio(await answer(v2.GET('/api/v2/audio/devices')));
}

export function readAudio(audio: components['schemas']['AudioDevices']): Audio {
	const inputs = audio.items.map((input) => ({ ...input, system: systemOf(input) }));
	return {
		inputs,
		chosen: inputs.find(({ id }) => id === audio.chosen_id),
		reason: audio.reason ?? undefined,
		beatReason: audio.beat_reason ?? undefined,
		state: audio.state
	};
}

export async function chooseInput({ id }: AudioInput): Promise<void> {
	await updateConfig({ audio: { audio_device_id: id } });
}

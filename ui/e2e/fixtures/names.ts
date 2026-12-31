import { m } from '../../src/lib/paraglide/messages.js';
import schemas from '../../api/schemas.json' with { type: 'json' };

/** The texts that the page has from LedFx, such as what an option is called. Its own ones are in `m`. */
export { default as ledfxTexts } from '../../../ledfx/translations/en.json' with { type: 'json' };

/** What LedFx calls an effect, a device or an integration. */
export function typeName(
	kind: 'audio_server' | 'device' | 'effect' | 'effect_part' | 'hub' | 'integration',
	type: string
): string {
	const { name } = schemas.find((each) => each.kind === kind && each.type === type) ?? {};
	if (!name) throw new Error(`api/schemas.json has no name for the ${kind} "${type}"`);
	return name;
}

/** Names in a sentence, as the page writes them there. */
export const quoted = (...names: string[]): string =>
	new Intl.ListFormat('en-GB').format(names.map((name) => m.shared_quoted({ name })));

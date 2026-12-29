// Whose work LedFx and this page are built with, and what the licenses say.
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import { getPageLicenses } from '../page-licenses';

export interface License extends Pick<
	components['schemas']['License'],
	'name' | 'version' | 'license' | 'url'
> {
	/** The whole text. Null when there is none. */
	text: () => Promise<string | null>;
}
export interface Licenses {
	ofLedFx: License[];
	ofPage: License[];
}

export async function getLicenses(): Promise<Licenses> {
	const [ofLedFx, ofPage] = await Promise.all([
		answer(v2.GET('/api/v2/licenses')),
		getPageLicenses()
	]);
	return {
		ofLedFx: ofLedFx.map(({ id, has_text, ...about }) => ({
			...about,
			text: async () => (has_text ? await getText(id) : null)
		})),
		ofPage: ofPage.map(({ text, ...about }) => ({ ...about, text: async () => text }))
	};
}

/** Some are long, so LedFx tells them one by one. */
async function getText(license_id: string): Promise<string | null> {
	const { text } = await answer(
		v2.GET('/api/v2/licenses/{license_id}', { params: { path: { license_id } } })
	);
	return text;
}

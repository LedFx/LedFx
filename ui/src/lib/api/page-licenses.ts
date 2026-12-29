// Whose work is in this page, as its build has written it down.
import type { PageLicense } from '../page-license';
import { m } from '../paraglide/messages.js';
import { ROOT } from './address';
import { ApiError } from './errors';

export async function getPageLicenses(): Promise<PageLicense[]> {
	// The file has the same name in every version of the page.
	const answer = await fetch(`${ROOT}/static/licenses.json`, { cache: 'no-cache' }).catch(() => {
		throw new ApiError(0, m.errors_no_answer());
	});
	if (!answer.ok) throw ApiError.fromAnswer(answer.status, undefined);
	return answer.json();
}

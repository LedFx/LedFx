import { toast } from 'svelte-sonner';
import { messageOf } from '$lib/api/errors';

/** Does what the user asked for at once, and tells them when it fails. For a form, see Submission. */
export async function attempt(failure: string, action: () => Promise<unknown>): Promise<boolean> {
	try {
		await action();
		return true;
	} catch (error) {
		toast.error(failure, { description: messageOf(error) });
		return false;
	}
}

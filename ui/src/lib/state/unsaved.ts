// Which forms hold changes that leaving the page would lose, and what is on its way to LedFx.
interface Form {
	isUnsaved: () => boolean;
	/** Its last save, which may still be under way. */
	saving: () => Promise<unknown> | undefined;
}
const forms = new Set<Form>();

/** Both are asked again each time. Returns what takes it off the list. */
export function watchUnsaved(
	isUnsaved: Form['isUnsaved'],
	saving: Form['saving'] = () => undefined
): () => void {
	const form = { isUnsaved, saving };
	forms.add(form);
	return () => forms.delete(form);
}

export const hasUnsaved = () => [...forms].some(({ isUnsaved }) => isUnsaved());

/** Resolves when no save is under way, whether LedFx took it or refused it. */
export async function saved(): Promise<void> {
	const saves = () => [...forms].map(({ saving }) => saving());
	const ended = saves();
	await Promise.allSettled(ended);
	// Another form may have begun to save meanwhile.
	if (saves().some((save) => !ended.includes(save))) await saved();
}

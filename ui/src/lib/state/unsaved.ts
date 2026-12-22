// Which forms hold changes that leaving the page would lose.
const forms = new Set<() => boolean>();

/** Asked again each time. Returns what takes it off the list. */
export function watchUnsaved(isUnsaved: () => boolean): () => void {
	forms.add(isUnsaved);
	return () => forms.delete(isUnsaved);
}

export const hasUnsaved = () => [...forms].some((isUnsaved) => isUnsaved());

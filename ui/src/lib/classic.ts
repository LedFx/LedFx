// The page before this one, which LedFx serves at classic/ until the release candidate of 3.0.0.
// All of this goes with it.

/** The first part of its addresses for what is only there. It takes them in any case. */
const ONLY_THERE = ['visualiser', 'yzflow', 'reactflow', 'graph', 'user', 'connect'];

/** Where a visit that is meant for the classic page has to go, if this is one. */
export function classicAddress(hash: string): string | undefined {
	const section = hash.replace(/^#?\/?/, '').split(/[/?]/)[0]!;
	return ONLY_THERE.includes(section.toLowerCase()) ? `classic/${hash}` : undefined;
}

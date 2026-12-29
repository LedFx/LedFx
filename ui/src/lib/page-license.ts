/** Of somebody's work that is in this page: scripts/licenses.ts writes them down with each build. */
export interface PageLicense {
	name: string;
	version: string | null;
	/** Its short name, such as MIT. */
	license: string | null;
	/** Where the work is from. */
	url: string;
	text: string | null;
}

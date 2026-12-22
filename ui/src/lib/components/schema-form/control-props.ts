/** What a control for one setting gets from its row. */
export interface ControlProps {
	id: string;
	value: unknown;
	disabled?: boolean;
	'aria-invalid'?: true;
	'aria-describedby'?: string;
	'aria-label'?: string;
	/** What it returns can be waited for: LedFx has the value then, or has refused it. */
	onchange: (value: unknown) => unknown;
}

// The pads of a venue: a grid of colours, row by row.
import { colorAt } from '$lib/schema/gradient';

export interface Grid {
	rows: number;
	columns: number;
	/** A CSS colour or gradient for each place. */
	pads: string[];
}

const RAINBOW = ['#ff0000', '#ffff00', '#00ff00', '#00ffff', '#0000ff', '#ff00ff', '#ff0000'].map(
	(color, i, { length }) => ({ color, at: (i / (length - 1)) * 100 })
);

/** The grid in another size. Each pad keeps its row and column; new places get a colour of the rainbow. */
export function resized({ rows, columns, pads }: Grid, to: Omit<Grid, 'pads'>): Grid {
	const count = to.rows * to.columns;
	return {
		...to,
		pads: Array.from({ length: count }, (_, i) => {
			const [row, column] = [Math.floor(i / to.columns), i % to.columns];
			const kept = row < rows && column < columns ? pads[row * columns + column] : undefined;
			return kept ?? colorAt(RAINBOW, (i / count) * 100);
		})
	};
}

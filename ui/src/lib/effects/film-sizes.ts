/** How a ready-made effect is recorded, on what it suits: a strip, or else a small matrix. */
export const FILM = {
	seconds: 4,
	strip: { columns: 64, rows: 1, frames: 120 },
	matrix: { columns: 32, rows: 16, frames: 60 }
} as const;

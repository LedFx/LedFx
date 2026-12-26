// For tests: after vi.mock('../http'), no request is sent, and each gives what the test says.
import { vi } from 'vitest';

export const v2 = { GET: vi.fn(), POST: vi.fn(), PATCH: vi.fn(), PUT: vi.fn(), DELETE: vi.fn() };
export const answer = async (sent: Promise<unknown>) => sent;
export const inPageLanguage = () => undefined;
export const textOf = vi.fn(async (): Promise<string | undefined> => undefined);

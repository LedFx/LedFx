// "npm run dev": Vite in front of a throwaway LedFx with dummy lights, or in front of the
// LedFx at LEDFX_URL if that is set.
import { spawn } from 'node:child_process';
import { resolve } from 'node:path';
import { startLedfx } from './ledfx.ts';

const ledfx = process.env.LEDFX_URL ? undefined : await startLedfx();
const url = process.env.LEDFX_URL || ledfx?.url;
console.log(`LedFx: ${url}`);
// Not with npx: on Windows that is npx.cmd, which spawn doesn't find without a shell.
const viteFile = resolve(import.meta.dirname, '../node_modules/vite/bin/vite.js');
const vite = spawn(process.execPath, [viteFile, ...process.argv.slice(2)], {
	stdio: 'inherit',
	env: { ...process.env, LEDFX_URL: url }
});
for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => vite.kill('SIGTERM'));
vite.on('exit', async (code) => {
	await ledfx?.stop();
	process.exit(code ?? 0);
});

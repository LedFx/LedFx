// "npm run dev": Vite in front of a throwaway LedFx with dummy lights, or in front of the
// LedFx at LEDFX_URL if that is set.
import { spawn } from 'node:child_process';
import { startLedfx } from './ledfx.ts';

const ledfx = process.env.LEDFX_URL ? undefined : await startLedfx();
const url = process.env.LEDFX_URL || ledfx?.url;
console.log(`LedFx: ${url}`);
const vite = spawn('npx', ['vite', ...process.argv.slice(2)], {
	stdio: 'inherit',
	env: { ...process.env, LEDFX_URL: url }
});
for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => vite.kill('SIGTERM'));
vite.on('exit', async (code) => {
	await ledfx?.stop();
	process.exit(code ?? 0);
});

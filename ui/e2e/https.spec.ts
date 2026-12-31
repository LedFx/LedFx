import { execFileSync } from 'node:child_process';
import { mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { startLedfx } from '../scripts/ledfx.ts';
import { expect, PANEL, test } from './fixtures/ledfx';
import { m } from '../src/lib/paraglide/messages.js';

test.use({ ignoreHTTPSErrors: true }); // nobody signed the certificate

test('over HTTPS the page connects with wss, and shows the lights live', async ({
	page
}, testInfo) => {
	const certificate = testInfo.outputPath('certificate');
	makeCertificate(certificate);
	const ledfx = await startLedfx({ certificate });
	const sockets: string[] = [];
	let frames = 0;
	page.on('websocket', (socket) => {
		sockets.push(socket.url());
		socket.on('framereceived', ({ payload }) => {
			if (typeof payload !== 'string') frames++;
		});
	});

	try {
		await page.goto(`${ledfx.secureUrl}/#/lights/${PANEL}`);

		await expect(page.getByLabel(m.light_preview_label({ name: 'Panel' }))).toHaveJSProperty(
			'height',
			16
		);
		await expect.poll(() => frames).toBeGreaterThan(5);
		const secure = ledfx.secureUrl.replace('https:', 'wss:');
		expect(new Set(sockets)).toEqual(new Set([`${secure}/api/v2/websocket`]));
	} finally {
		await ledfx.stop();
	}
});

/** @param folder where LedFx's two files go; it is not there yet */
function makeCertificate(folder: string) {
	mkdirSync(folder, { recursive: true });
	const files = ['-keyout', join(folder, 'privkey.pem'), '-out', join(folder, 'fullchain.pem')];
	const kind = ['-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes'];
	const about = ['-days', '2', '-subj', '/CN=127.0.0.1', '-addext', 'subjectAltName=IP:127.0.0.1'];
	execFileSync('openssl', ['req', '-x509', ...kind, ...about, ...files], { stdio: 'pipe' });
}

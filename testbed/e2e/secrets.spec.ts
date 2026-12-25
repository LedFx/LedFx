// Passwords and tokens stay with LedFx: not in an export, an answer or its log.
import { ACCOUNT } from '../setup/accounts.ts';
import { expect, type LedFx, logged, test } from './fixtures.ts';

const LOGIN = 'lights:open-sesame';
const KEY = 'key-in-the-path';

/** Those that give LedFx a token of their own. They are at one address, so one at a time. */
const PAIRED = [
	{
		type: 'nanoleaf',
		light: 'nanoleaf',
		count: 9,
		config: { ip_address: 'wall', sync_mode: 'UDP' }
	},
	{ type: 'hue', light: 'hue', count: 3, config: { ip_address: 'wall', group_name: 'Testbed' } }
];
type Paired = (typeof PAIRED)[number];

async function addAllThatHaveSecrets(ledfx: LedFx, { type, config }: Paired) {
	const broker = { ip_address: 'mosquitto', ...ACCOUNT };
	for (const [type, more] of [
		['mqtt', { topic: 'ledfx' }],
		['mqtt_hass', {}]
	] as const) {
		const config = { name: type, ...broker, ...more };
		const { id } = await ledfx.call('POST', '/api/v2/integrations', { type, config });
		await ledfx.call('PATCH', `/api/v2/integrations/${id}`, { active: true });
	}
	await ledfx.addSendspin('With a login', `ws://${LOGIN}@sendspin:8927/sendspin`);
	await ledfx.addSendspin('With a key', `ws://sendspin:8927/${KEY}/sendspin`);
	// It listens to that one, which refuses: an error may not tell the key either.
	const { items } = await ledfx.call('GET', '/api/v2/audio/devices');
	const { id } = items.find(({ name }: { name: string }) => name === 'With a key');
	await ledfx.call('PATCH', '/api/v2/config', { audio: { audio_device_id: id } });
	await ledfx.setEffect(await ledfx.addDevice(type, { name: 'Wall', ...config }), 'energy', {});
}

/** What the export that has them holds under these names. */
function secretsIn(value: unknown, found: string[] = []): string[] {
	if (value === null || typeof value !== 'object') return found;
	for (const [key, each] of Object.entries(value)) {
		const isSecret = ['password', 'auth_token', 'clientkey'].includes(key) || key === 'username';
		if (isSecret && typeof each === 'string' && each && each !== ACCOUNT.username) found.push(each);
		else secretsIn(each, found);
	}
	return found;
}

for (const paired of PAIRED)
	test(`${paired.type}: they are in no answer, no export and no log, and an import keeps them`, async ({
		ledfx,
		wall
	}) => {
		const start = new Date();
		const lit = async () => (await wall.pixels(paired.light)).length;
		await addAllThatHaveSecrets(ledfx, paired);
		await expect.poll(lit).toBe(paired.count);

		const all = await ledfx.call('GET', '/api/v2/config/export?include_secrets=true');
		const secrets = [...new Set([...secretsIn(all), 'open-sesame', KEY])];
		console.log(`  ${secrets.length} different secrets`);
		// The password of the broker, the login, the key in the path, and what the device gave.
		expect(secrets.length).toBeGreaterThanOrEqual(4);
		for (const each of ['open-sesame', KEY]) expect(JSON.stringify(all)).toContain(each);

		const exported = await ledfx.call('GET', '/api/v2/config/export');
		const places: Record<string, string> = { 'the export': JSON.stringify(exported) };
		for (const path of [
			'config',
			'devices',
			'hubs',
			'integrations',
			'sendspin-servers',
			'virtuals'
		]) {
			places[path] = JSON.stringify(await ledfx.call('GET', `/api/v2/${path}`));
		}
		await expect.poll(() => logged('ledfx', start)).toContain('Sendspin connection attempt failed');
		places['the log'] = logged('ledfx', start);
		for (const [place, text] of Object.entries(places)) {
			// The address of a server is whole where you change it, but for a login.
			const hidden =
				place === 'sendspin-servers' ? secrets.filter((each) => each !== KEY) : secrets;
			const shown = hidden.filter((secret) => text.includes(secret));
			expect(shown, `secrets in ${place}`).toEqual([]);
		}

		// LedFx restarts with the file, and has the secrets that it still knows.
		await ledfx.restartBy(() => ledfx.call('POST', '/api/v2/config/import', exported));
		const states = async () =>
			(await ledfx.call('GET', '/api/v2/integrations')).map(
				({ status }: { status: string }) => status
			);
		await expect.poll(states, { timeout: 45_000 }).toEqual(['connected', 'connected']);
		const again = await ledfx.call('GET', '/api/v2/config/export?include_secrets=true');
		expect([...new Set([...secretsIn(again), 'open-sesame', KEY])].toSorted()).toEqual(
			secrets.toSorted()
		);
		for (const each of ['open-sesame', KEY]) expect(JSON.stringify(again)).toContain(each);
		await wall.clear();
		await expect.poll(lit).toBe(paired.count);
	});

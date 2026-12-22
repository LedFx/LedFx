import type { Page } from '@playwright/test';
import { ACCOUNT } from '../setup/accounts.ts';
import { expect, inside } from './fixtures.ts';

/** Sends what starts a scene, to the topic that connectToBroker's users give LedFx. */
export function publish(message: string) {
	const login = ['-u', ACCOUNT.username, '-P', ACCOUNT.password];
	inside('mosquitto', ['mosquitto_pub', ...login, '-t', 'ledfx/SCENE', '-m', message]);
}

/**
 * Connects LedFx to the broker through the UI, as somebody would, and with the right password waits
 * until it is connected. Gives the form.
 */
export async function connectToBroker(
	page: Page,
	integration: 'mqtt' | 'mqtt_hass',
	settings: Record<string, string> = {},
	password = ACCOUNT.password
) {
	await page.goto(`/#/add-integration/${integration}`);
	const form = page.getByRole('form', { name: 'Integration settings' });
	const all = { 'Address of the broker': 'mosquitto', 'User name': ACCOUNT.username, ...settings };
	for (const [name, value] of Object.entries(all)) {
		await form.getByLabel(new RegExp(`^${name}`)).fill(value);
	}
	await form.getByLabel('Password', { exact: true }).fill(password);
	await form.getByRole('button', { name: 'Connect', exact: true }).click();
	if (password === ACCOUNT.password) {
		await expect(page.getByText('Connected', { exact: true })).toBeVisible();
	}
	return form;
}

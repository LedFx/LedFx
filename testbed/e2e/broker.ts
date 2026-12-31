import type { Page } from '@playwright/test';
import { ACCOUNT } from '../setup/accounts.ts';
import { expect, inside } from './fixtures.ts';
import { say } from './texts.ts';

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
	const form = page.getByRole('form', { name: say('shared_integration_settings') });
	const all = { ip_address: 'mosquitto', username: ACCOUNT.username, password, ...settings };
	for (const [setting, value] of Object.entries(all)) {
		await form.locator(`[data-field="${setting}"] input`).fill(value);
	}
	await form.getByRole('button', { name: say('action_add'), exact: true }).click();
	if (password === ACCOUNT.password) {
		await expect(
			page.getByText(say('integration_status_connected'), { exact: true })
		).toBeVisible();
	}
	return form;
}

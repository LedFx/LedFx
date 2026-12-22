// What people need to know to set up an integration, by its type. LedFx only has its settings. The facts
// are from the makers' own pages; each guide names them.
import type { Component } from 'svelte';
import HouseIcon from '@lucide/svelte/icons/house';
import MessageSquareIcon from '@lucide/svelte/icons/message-square';
import LampIcon from '@lucide/svelte/icons/lamp-desk';
import SlidersIcon from '@lucide/svelte/icons/sliders-vertical';
import type { Integration } from '$lib/api/types';
import DmxLinks from '$lib/components/dmx-links.svelte';
import HomeAssistantEntities from '$lib/components/home-assistant-entities.svelte';
import MqttMessages from '$lib/components/mqtt-messages.svelte';
import QlcLinks from '$lib/components/qlc-links.svelte';
import { m } from '$lib/paraglide/messages.js';

/** A text, asked for where it is shown. */
type Text = () => string;

export interface Need {
	title: Text;
	text: Text;
	link?: { label: Text; url: string };
	/** Something to type elsewhere. */
	command?: string;
}

export interface Guide {
	icon: Component;
	/** What you get from it. */
	gives: Text[];
	/** What has to be there before it can connect. */
	needs: Need[];
	/** LedFx can search the network for what it connects to: a broker. No schema says so yet. */
	findsBroker?: true;
	/** Where to look when it doesn't connect, the likeliest first. */
	checks: Text[];
	/** What to do with it: this is on its page. */
	use: { title: Text; part: Component<{ of: Integration }> };
}

const IN_DOCKER = m.integration_guides_check_docker;

export const GUIDES: Partial<Record<string, Guide>> = {
	// https://www.home-assistant.io/integrations/mqtt/
	// https://github.com/home-assistant/addons/blob/master/mosquitto/DOCS.md
	mqtt_hass: {
		icon: HouseIcon,
		findsBroker: true,
		gives: [
			m.integration_guides_hass_gives_lights,
			m.integration_guides_hass_gives_scenes,
			m.integration_guides_hass_gives_automations
		],
		needs: [
			{
				title: m.integration_guides_hass_mqtt_title,
				text: m.integration_guides_hass_mqtt_text,
				link: {
					label: m.integration_guides_hass_mqtt_link,
					url: 'https://my.home-assistant.io/redirect/config_flow_start/?domain=mqtt'
				}
			},
			{
				title: m.integration_guides_hass_user_title,
				text: m.integration_guides_hass_user_text,
				link: {
					label: m.integration_guides_hass_user_link,
					url: 'https://my.home-assistant.io/redirect/users/'
				}
			}
		],
		checks: [
			m.integration_guides_hass_check_address,
			m.integration_guides_hass_check_login,
			m.integration_guides_hass_check_broker,
			IN_DOCKER
		],
		use: { title: m.integration_guides_hass_use, part: HomeAssistantEntities }
	},
	mqtt: {
		icon: MessageSquareIcon,
		findsBroker: true,
		gives: [m.integration_guides_mqtt_gives_scenes, m.integration_guides_mqtt_gives_presence],
		needs: [
			{
				title: m.integration_guides_mqtt_broker_title,
				text: m.integration_guides_mqtt_broker_text
			}
		],
		checks: [
			m.integration_guides_mqtt_check_address,
			m.integration_guides_mqtt_check_login,
			m.integration_guides_mqtt_check_remote,
			IN_DOCKER
		],
		use: { title: m.integration_guides_mqtt_use, part: MqttMessages }
	},
	// https://docs.qlcplus.org/v5/advanced/web-interface
	qlc: {
		icon: SlidersIcon,
		gives: [m.integration_guides_qlc_gives_buttons, m.integration_guides_qlc_gives_together],
		needs: [
			{
				title: m.integration_guides_qlc_web_title,
				text: m.integration_guides_qlc_web_text,
				command: 'qlcplus5 --web'
			},
			{
				title: m.integration_guides_qlc_console_title,
				text: m.integration_guides_qlc_console_text
			}
		],
		checks: [
			m.integration_guides_qlc_check_web,
			m.integration_guides_qlc_check_address,
			m.integration_guides_qlc_check_auth,
			IN_DOCKER
		],
		use: { title: m.integration_guides_qlc_use, part: QlcLinks }
	},
	// https://docs.qlcplus.org/v5/plugins/art-net
	// https://support.soundswitch.com/en/support/solutions/articles/69000847590
	dmx_input: {
		icon: LampIcon,
		gives: [
			m.integration_guides_desk_gives_pads,
			m.integration_guides_desk_gives_faders,
			m.integration_guides_desk_gives_lamps
		],
		needs: [
			{
				title: m.integration_guides_desk_artnet_title,
				text: m.integration_guides_desk_artnet_text,
				link: {
					label: m.integration_guides_desk_artnet_link,
					url: 'https://support.soundswitch.com/en/support/solutions/articles/69000847590-connecting-soundswitch-with-third-party-visualizers-using-art-net'
				}
			},
			{
				title: m.integration_guides_desk_address_title,
				text: m.integration_guides_desk_address_text
			}
		],
		checks: [m.integration_guides_desk_check_port, m.integration_guides_desk_check_docker],
		use: { title: m.integration_guides_desk_use, part: DmxLinks }
	}
};

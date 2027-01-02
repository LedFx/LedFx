// What people need to know to set up an integration, by its type. LedFx only has its settings. The facts
// are from the makers' own pages; each guide names them.
import type { Component } from 'svelte';
import AudioLinesIcon from '@lucide/svelte/icons/audio-lines';
import HouseIcon from '@lucide/svelte/icons/house';
import MusicIcon from '@lucide/svelte/icons/music';
import MessageSquareIcon from '@lucide/svelte/icons/message-square';
import LampIcon from '@lucide/svelte/icons/lamp-desk';
import SpeakerIcon from '@lucide/svelte/icons/speaker';
import SlidersIcon from '@lucide/svelte/icons/sliders-vertical';
import FadersIcon from '@lucide/svelte/icons/sliders-horizontal';
import type { Integration, Settings } from '$lib/api/types';
import BrokerSearch from '$lib/components/broker-search.svelte';
import DmxLinks from '$lib/components/dmx-links.svelte';
import HomeAssistantEntities from '$lib/components/home-assistant-entities.svelte';
import MqttMessages from '$lib/components/mqtt-messages.svelte';
import MusicAssistantSearch from '$lib/components/music-assistant-search.svelte';
import OscLinks from '$lib/components/osc-links.svelte';
import QlcLinks from '$lib/components/qlc-links.svelte';
import SongMoments from '$lib/components/song-moments.svelte';
import SpeakerChoice from '$lib/components/speaker-choice.svelte';
import WledSound from '$lib/components/wled-sound.svelte';
import { m } from '$lib/paraglide/messages.js';
import type { Field } from '$lib/schema/fields';
import type { LedFx } from '$lib/state/ledfx.svelte';
import { startOf } from '$lib/wled-sound';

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
	/** Another way that suits most people better. The page says it first. */
	better?: Need;
	/** What you get from it. */
	gives: Text[];
	/** What has to be there before it can connect. */
	needs: Need[];
	/** Searches the network for what it connects to, and fills in the form. */
	search?: Component<{ choose: (settings: Settings) => void }>;
	/** Where to look when it doesn't connect, the likeliest first. */
	checks: Text[];
	/** What to do with it: this is on its page. */
	use: { title: Text; part: Component<{ of: Integration }> };
	/** The settings that are changed there, and in no form. */
	settings?: string[];
	/** What goes with it, where that is something a person made. */
	removes?: Text;
	/** What a new one starts with. */
	start?: (ledfx: LedFx) => Settings;
}

const IN_DOCKER = m.integration_guides_check_docker;

export const GUIDES: Partial<Record<string, Guide>> = {
	// https://www.home-assistant.io/integrations/mqtt/
	// https://github.com/home-assistant/addons/blob/master/mosquitto/DOCS.md
	mqtt_hass: {
		icon: HouseIcon,
		better: {
			title: m.integration_guides_hass_better_title,
			text: m.integration_guides_hass_better_text,
			link: {
				label: m.integration_guides_hass_better_link,
				url: 'https://github.com/LedFx/home-assistant-integration#readme'
			}
		},
		search: BrokerSearch,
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
		search: BrokerSearch,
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
	},
	// https://hexler.net/touchosc/manual/connections-osc
	// https://qlab.app/docs/v5/networking/network-cues/
	// https://bitfocus.io/connections/generic-osc
	osc_control: {
		icon: FadersIcon,
		gives: [
			m.integration_guides_osc_gives_buttons,
			m.integration_guides_osc_gives_faders,
			m.integration_guides_osc_gives_choose
		],
		needs: [
			{
				title: m.integration_guides_osc_program_title,
				text: m.integration_guides_osc_program_text
			},
			{
				title: m.integration_guides_osc_port_title,
				text: m.integration_guides_osc_port_text
			}
		],
		checks: [m.integration_guides_osc_check_port, m.integration_guides_osc_check_docker],
		use: { title: m.integration_guides_osc_use, part: OscLinks },
		removes: m.integration_guides_osc_removes
	},
	// https://kno.wled.ge/advanced/audio-reactive/
	wled_audio_sync: {
		icon: AudioLinesIcon,
		gives: [
			m.integration_guides_wled_gives_effects,
			m.integration_guides_wled_gives_no_microphone,
			m.integration_guides_wled_gives_set_up
		],
		needs: [
			{
				title: m.integration_guides_wled_version_title,
				text: m.integration_guides_wled_version_text,
				link: {
					label: m.integration_guides_wled_version_link,
					url: 'https://kno.wled.ge/advanced/audio-reactive/'
				}
			},
			{
				title: m.integration_guides_wled_effect_title,
				text: m.integration_guides_wled_effect_text
			}
		],
		checks: [m.integration_guides_wled_check_docker],
		use: { title: m.integration_guides_wled_use, part: WledSound },
		settings: ['send_to', 'device_ids'],
		start: startOf
	},
	// https://developer.spotify.com/personal/documentation/soloist
	spotify: {
		icon: MusicIcon,
		gives: [
			m.integration_guides_spotify_gives_song,
			m.integration_guides_spotify_gives_scenes,
			m.integration_guides_spotify_gives_buttons
		],
		needs: [
			{
				title: m.integration_guides_spotify_soloist_title,
				text: m.integration_guides_spotify_soloist_text,
				link: {
					label: m.integration_guides_spotify_soloist_link,
					url: 'https://developer.spotify.com/personal/documentation/soloist/reference/downloads-and-updates'
				}
			},
			{
				title: m.integration_guides_spotify_key_title,
				text: m.integration_guides_spotify_key_text,
				command: './soloist setup-api-key',
				link: {
					label: m.integration_guides_spotify_key_link,
					url: 'https://developer.spotify.com/dashboard/soloist'
				}
			},
			{
				title: m.integration_guides_spotify_start_title,
				text: m.integration_guides_spotify_start_text,
				command: './soloist --device-name LedFx --ws 127.0.0.1:9090'
			},
			{
				title: m.integration_guides_spotify_choose_title,
				text: m.integration_guides_spotify_choose_text
			}
		],
		checks: [
			m.integration_guides_spotify_check_running,
			m.integration_guides_spotify_check_port,
			m.integration_guides_spotify_check_old,
			m.integration_guides_spotify_check_docker
		],
		use: { title: m.song_moments_list, part: SongMoments },
		removes: m.integration_guides_spotify_removes
	},
	// https://www.music-assistant.io/settings/profile/#long-lived-access-tokens
	// https://www.music-assistant.io/faq/how-to/#access-the-ma-views-directly-via-url
	music_assistant: {
		icon: SpeakerIcon,
		search: MusicAssistantSearch,
		gives: [
			m.integration_guides_music_assistant_gives_song,
			m.integration_guides_music_assistant_gives_cover,
			m.integration_guides_music_assistant_gives_buttons
		],
		needs: [
			{
				title: m.integration_guides_music_assistant_other_title,
				text: m.integration_guides_music_assistant_other_text
			},
			{
				title: m.integration_guides_music_assistant_token_title,
				text: m.integration_guides_music_assistant_token_text,
				link: {
					label: m.integration_guides_music_assistant_token_link,
					url: 'https://www.music-assistant.io/settings/profile/#long-lived-access-tokens'
				}
			}
		],
		checks: [
			m.integration_guides_music_assistant_check_address,
			m.integration_guides_music_assistant_check_version,
			m.integration_guides_music_assistant_check_token,
			IN_DOCKER
		],
		use: { title: m.integration_guides_music_assistant_use, part: SpeakerChoice },
		settings: ['speaker']
	}
};

/** The settings that a form shows: the others are changed in the integration's own part of its page. */
export const formFields = (fields: Field[], guide: Guide | undefined) =>
	fields.filter(({ key }) => !guide?.settings?.includes(key));

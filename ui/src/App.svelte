<script lang="ts">
	import { ModeWatcher } from 'mode-watcher';
	import { onMount, type Component } from 'svelte';
	import { focusTitle } from '$lib/focus';
	import AppShell from '$lib/components/app-shell.svelte';
	import LeaveDialog from '$lib/components/leave-dialog.svelte';
	import ReloadNotice from '$lib/components/reload-notice.svelte';
	import { Toaster } from '$lib/components/ui/sonner';
	import { m } from '$lib/paraglide/messages.js';
	import { router, type Route } from '$lib/router.svelte';
	import { LedFx, provideLedFx } from '$lib/state/ledfx.svelte';
	import AboutPage from './pages/about-page.svelte';
	import LicensesPage from './pages/licenses-page.svelte';
	import ReportFilePage from './pages/report-file-page.svelte';
	import AddDevicePage from './pages/add-device-page.svelte';
	import AudioPage from './pages/audio-page.svelte';
	import ColorsPage from './pages/colors-page.svelte';
	import DevicePage from './pages/device-page.svelte';
	import DeviceFullScreenPage from './pages/device-full-screen-page.svelte';
	import ScenesPage from './pages/scenes-page.svelte';
	import DevicesPage from './pages/devices-page.svelte';
	import EffectEditorPage from './pages/effect-editor-page.svelte';
	import ExplorePage from './pages/explore-page.svelte';
	import AddIntegrationPage from './pages/add-integration-page.svelte';
	import AddSoundServerPage from './pages/add-sound-server-page.svelte';
	import OwnEffectsPage from './pages/own-effects-page.svelte';
	import NowPlayingPage from './pages/now-playing-page.svelte';
	import SoundServerPage from './pages/sound-server-page.svelte';
	import HubPage from './pages/hub-page.svelte';
	import IntegrationPage from './pages/integration-page.svelte';
	import FullScreenPage from './pages/full-screen-page.svelte';
	import LightLayoutPage from './pages/light-layout-page.svelte';
	import LightPage from './pages/light-page.svelte';
	import LightSettingsPage from './pages/light-settings-page.svelte';
	import LightsPage from './pages/lights-page.svelte';
	import LivePage from './pages/live-page.svelte';
	import LogPage from './pages/log-page.svelte';
	import PlaylistPage from './pages/playlist-page.svelte';
	import SettingsPage from './pages/settings-page.svelte';
	import VenuePage from './pages/venue-page.svelte';
	import VenuesPage from './pages/venues-page.svelte';
	import NotFoundPage from './pages/not-found-page.svelte';

	// eslint-disable-next-line @typescript-eslint/no-explicit-any -- each takes the params of its route
	const PAGES: Record<Route['name'], Component<any>> = {
		lights: LightsPage,
		colors: ColorsPage,
		light: LightPage,
		'light-settings': LightSettingsPage,
		'light-layout': LightLayoutPage,
		'full-screen': FullScreenPage,
		'own-effects': OwnEffectsPage,
		'effect-editor': EffectEditorPage,
		integration: IntegrationPage,
		'add-integration': AddIntegrationPage,
		scenes: ScenesPage,
		playlist: PlaylistPage,
		venues: VenuesPage,
		venue: VenuePage,
		live: LivePage,
		audio: AudioPage,
		'now-playing': NowPlayingPage,
		'sound-server': SoundServerPage,
		'add-sound-server': AddSoundServerPage,
		devices: DevicesPage,
		device: DevicePage,
		'device-full-screen': DeviceFullScreenPage,
		hub: HubPage,
		'add-device': AddDevicePage,
		explore: ExplorePage,
		settings: SettingsPage,
		log: LogPage,
		about: AboutPage,
		licenses: LicensesPage,
		'report-file': ReportFilePage,
		'not-found': NotFoundPage
	};

	const { name, ...params } = $derived(router.current);
	const Page = $derived(PAGES[name]);

	const ledfx = new LedFx();
	provideLedFx(ledfx);
	onMount(() => ledfx.connect());

	let first = true;
	$effect(() => {
		void router.current;
		if (first) {
			first = false;
			return;
		}
		// Put the focus where the new page starts.
		void focusTitle();
	});
</script>

<ModeWatcher />
<LeaveDialog />
{#snippet page()}
	<!-- A new page for each address, so none keeps the state of another light or device. -->
	{#key router.current}
		<Page {...params} />
	{/key}
{/snippet}
{#if name === 'full-screen' || name === 'device-full-screen'}
	<!-- It has nothing unsaved there, so it says nothing. -->
	<ReloadNotice />
	{@render page()}
{:else}
	<Toaster
		position="top-center"
		containerAriaLabel={m.app_messages()}
		closeButtonAriaLabel={m.action_close()}
	/>
	<AppShell>{@render page()}</AppShell>
{/if}

<script lang="ts">
	import AudioLinesIcon from '@lucide/svelte/icons/audio-lines';
	import CpuIcon from '@lucide/svelte/icons/cpu';
	import LightbulbIcon from '@lucide/svelte/icons/lightbulb';
	import MoonIcon from '@lucide/svelte/icons/moon';
	import PauseIcon from '@lucide/svelte/icons/pause';
	import PlayIcon from '@lucide/svelte/icons/play';
	import SettingsIcon from '@lucide/svelte/icons/settings';
	import SparklesIcon from '@lucide/svelte/icons/sparkles';
	import SunIcon from '@lucide/svelte/icons/sun';
	import { mode, toggleMode } from 'mode-watcher';
	import type { Snippet } from 'svelte';
	import { Button } from '$lib/components/ui/button';
	import { Skeleton } from '$lib/components/ui/skeleton';
	import { m } from '$lib/paraglide/messages.js';
	import { href, router } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { preferences } from '$lib/state/preferences.svelte';

	import BrandMark from './brand-mark.svelte';
	import CrashReportQuestion from './crash-report-question.svelte';
	import UpdateNotice from './update-notice.svelte';

	let { children }: { children: Snippet } = $props();
	const ledfx = useLedFx();

	const sections = [
		{
			name: m.page_lights(),
			route: { name: 'lights' },
			icon: LightbulbIcon,
			covers: ['lights', 'light', 'light-settings', 'light-layout', 'colors']
		},
		{
			name: m.page_scenes(),
			route: { name: 'scenes' },
			icon: SparklesIcon,
			covers: ['scenes', 'playlist', 'venues', 'venue']
		},
		{
			name: m.page_audio(),
			route: { name: 'audio' },
			icon: AudioLinesIcon,
			covers: ['audio', 'now-playing', 'sound-server', 'add-sound-server']
		},
		{
			name: m.page_devices(),
			route: { name: 'devices' },
			icon: CpuIcon,
			covers: ['devices', 'device', 'add-device']
		},
		{
			name: m.page_settings(),
			route: { name: 'settings' },
			icon: SettingsIcon,
			covers: ['settings', 'integration', 'add-integration', 'log', 'about']
		}
	] as const;

	// By what they are, not by what they say: a press must not take the focus away.
	const tools = $derived([
		{
			id: 'previews',
			label: preferences.previewsPaused
				? m.app_shell_resume_previews()
				: m.app_shell_pause_previews(),
			icon: preferences.previewsPaused ? PlayIcon : PauseIcon,
			onclick: () => preferences.togglePreviews()
		},
		{
			id: 'theme',
			label: mode.current === 'dark' ? m.app_shell_light_theme() : m.app_shell_dark_theme(),
			icon: mode.current === 'dark' ? SunIcon : MoonIcon,
			onclick: toggleMode
		}
	]);

	const connected = $derived(ledfx.status === 'ready');
	const isCurrent = (covers: readonly string[]) => covers.includes(router.current.name);
</script>

<div class="flex min-h-dvh flex-col md:flex-row">
	<header
		class="flex items-center gap-1 border-b bg-card px-4 py-2 md:sticky md:top-0 md:h-dvh md:w-52 md:flex-col md:items-stretch md:border-r md:border-b-0 md:p-3"
	>
		<a
			href="#/"
			class="mr-auto flex items-center gap-2 rounded-md px-1 text-lg font-semibold tracking-tight md:mr-0 md:px-2 md:py-2"
		>
			<BrandMark />{m.shared_ledfx()}
		</a>

		<nav
			aria-label={m.app_shell_main_navigation()}
			class="fixed inset-x-0 bottom-0 z-20 flex justify-around border-t bg-card pb-[env(safe-area-inset-bottom)] md:static md:mt-2 md:flex-col md:justify-start md:gap-1 md:border-t-0 md:pb-0"
		>
			{#each sections as { name, route, icon: Icon, covers } (name)}
				<a
					href={href(route)}
					aria-current={isCurrent(covers) ? 'page' : undefined}
					class="flex min-h-14 flex-1 flex-col items-center justify-center gap-1 rounded-md text-xs font-medium text-muted-foreground hover:text-foreground aria-[current]:text-foreground md:min-h-9 md:flex-none md:flex-row md:justify-start md:gap-3 md:px-3 md:text-sm md:hover:bg-accent/60 md:aria-[current]:bg-accent [&[aria-current]_svg]:text-primary-strong"
				>
					<Icon class="size-5 md:size-4" aria-hidden="true" />
					{name}
				</a>
			{/each}
		</nav>

		<div class="flex gap-1 md:mt-auto md:flex-col">
			{#each tools as { id, label, icon: Icon, onclick } (id)}
				<Button
					variant="ghost"
					class="h-10 text-muted-foreground md:h-9 md:justify-start md:px-3"
					{onclick}
				>
					<Icon />
					<span class="sr-only md:not-sr-only md:ml-1.5">{label}</span>
				</Button>
			{/each}
			{#if ledfx.system}
				<a
					href={href({ name: 'about' })}
					class="mt-1 hidden rounded-md px-3 py-1 text-xs text-muted-foreground tabular-nums hover:text-foreground md:block"
				>
					{m.shared_ledfx_version({ version: ledfx.system.version })}
				</a>
			{/if}
		</div>
	</header>

	<main class="min-w-0 flex-1 pb-20 md:pb-0">
		<div role="status" class="contents">
			{#if ledfx.loaded && !connected}
				<p class="sticky top-0 z-10 bg-primary banner text-primary-foreground">
					{m.app_shell_connection_lost()}
				</p>
			{:else if ledfx.system?.config_error}
				<p class="bg-destructive/15 banner text-destructive">
					{m.app_shell_config_error({ reason: ledfx.system.config_error })}
					<a href={href({ name: 'settings' })} class="underline underline-offset-4">
						{m.app_shell_config_error_link()}
					</a>
				</p>
			{:else if ledfx.loaded && (ledfx.audio.state === 'failed' || ledfx.error)}
				<p class="bg-destructive/15 banner text-destructive">
					{#if ledfx.audio.state === 'failed'}
						{m.app_shell_no_hearing({ reason: ledfx.audio.reason ?? '' })}
						<a href={href({ name: 'audio' })} class="underline underline-offset-4">
							{m.app_shell_choose_input()}
						</a>
					{:else}
						{m.app_shell_out_of_date({ reason: ledfx.error ?? '' })}
					{/if}
				</p>
			{/if}
		</div>
		{#if ledfx.loaded}<UpdateNotice />{/if}
		<div class="mx-auto max-w-[96rem] p-4 md:p-6 lg:p-8">
			{#if ledfx.loaded}
				{#if connected}<CrashReportQuestion />{/if}
				<!-- Without a connection a control would do nothing, so none can be used. -->
				<div inert={!connected} class={[!connected && 'opacity-60']}>
					{@render children()}
				</div>
			{:else if ledfx.status === 'reconnecting' || ledfx.error}
				<div class="grid min-h-[60dvh] place-content-center justify-items-center gap-2 text-center">
					<BrandMark class="mb-2 size-16" />
					<h1 class="text-xl font-semibold">{m.app_shell_no_answer()}</h1>
					<p class="max-w-prose text-sm text-muted-foreground">
						{ledfx.error ?? m.app_shell_no_answer_about()}
					</p>
				</div>
			{:else}
				<div class="grid gap-4 sm:grid-cols-2 xl:grid-cols-3" aria-label={m.app_shell_loading()}>
					{#each { length: 3 }, i (i)}<Skeleton class="h-44 rounded-xl" />{/each}
				</div>
			{/if}
		</div>
	</main>
</div>

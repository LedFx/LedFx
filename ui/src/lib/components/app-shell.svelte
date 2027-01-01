<script lang="ts">
	import MoonIcon from '@lucide/svelte/icons/moon';
	import PauseIcon from '@lucide/svelte/icons/pause';
	import PlayIcon from '@lucide/svelte/icons/play';
	import SunIcon from '@lucide/svelte/icons/sun';
	import { mode, toggleMode } from 'mode-watcher';
	import { onMount, untrack, type Snippet } from 'svelte';
	import { Button } from '$lib/components/ui/button';
	import { Skeleton } from '$lib/components/ui/skeleton';
	import { keepFocus } from '$lib/focus';
	import { newsOf } from '$lib/newer';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo, href, router, type Address } from '$lib/router.svelte';
	import { SECTIONS } from '$lib/sections';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { preferences } from '$lib/state/preferences.svelte';

	import BrandMark from './brand-mark.svelte';
	import ByItself from './by-itself.svelte';
	import LightsOffButton from './lights-off-button.svelte';
	import RecordingNotice from './recording-notice.svelte';
	import ReloadNotice from './reload-notice.svelte';
	import UpdateAway from './update-away.svelte';
	import UpdateDone from './update-done.svelte';
	import UpdateNotice from './update-notice.svelte';

	let { children }: { children: Snippet } = $props();
	const ledfx = useLedFx();

	// By what they are, not by what they say: a press must not take the focus away.
	const tools = $derived([
		{
			id: 'previews',
			label: preferences.previewsPaused
				? m.app_shell_play_previews()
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

	const newer = $derived(newsOf(ledfx.updates));

	/** A LedFx that hangs takes the request, and never answers. */
	const PATIENCE_MS = 10_000;
	let isLate = $state(false);
	onMount(() => {
		const timer = setTimeout(() => (isLate = true), PATIENCE_MS);
		return () => clearTimeout(timer);
	});

	/** The page for playing live has the screen to itself, and is dark, as the room is. */
	const isLive = $derived(router.current.name === 'live');

	/** What is wrong with LedFx itself, the worst first, and the page that helps. */
	const wrong = $derived.by(
		(): { text: string; help?: { label: string; page: Address } } | undefined => {
			const { audio, error, system } = ledfx;
			if (system?.config_error) {
				// With an id it has its config, and only can't write it now.
				if (system.id !== null) return { text: system.config_error };
				const help = {
					label: m.app_shell_config_error_link(),
					page: { name: 'settings' }
				} as const;
				return { text: m.app_shell_config_error({ reason: system.config_error }), help };
			}
			if (audio.state === 'failed') {
				const help = { label: m.app_shell_choose_input(), page: { name: 'audio' } } as const;
				return { text: m.app_shell_no_hearing({ reason: audio.reason ?? '' }), help };
			}
			if (ledfx.status === 'ready' && error)
				return { text: m.app_shell_out_of_date({ reason: error }) };
		}
	);

	const saysOff = $derived(ledfx.lightsOff && !isLive);
	const offText = $derived(ledfx.paused ? m.lights_off_only() : m.lights_off_now());
	let offLine = $state<HTMLElement>();
	// Its button goes with the line, also when somebody switches the lights on elsewhere.
	$effect.pre(() => {
		if (!saysOff && offLine?.contains(document.activeElement)) void keepFocus();
	});
	let lines = $state<({ settle: () => void } | undefined)[]>([]);
	// A page opens with what there is to say.
	$effect.pre(() => {
		void [router.current, ledfx.loaded];
		untrack(() => lines.forEach((line) => line?.settle()));
	});
	const isCurrent = (covers: readonly string[]) => covers.includes(router.current.name);
</script>

{#snippet menu()}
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
			{#each SECTIONS as { name, route, icon: Icon, covers } (route.name)}
				<a
					href={href(route)}
					aria-current={isCurrent(covers) ? 'page' : undefined}
					class="flex min-h-14 flex-1 flex-col items-center justify-center gap-1 rounded-md text-xs font-medium text-muted-foreground hover:text-foreground aria-[current]:text-foreground md:min-h-9 md:flex-none md:flex-row md:justify-start md:gap-3 md:px-3 md:text-sm md:hover:bg-accent/60 md:aria-[current]:bg-accent [&[aria-current]_svg]:text-primary-strong"
				>
					<Icon class="size-5 md:size-4" aria-hidden="true" />
					{name()}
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
			<!-- The room of its two lines is there before them: the buttons above stand on it. -->
			<div class="mt-1 hidden min-h-10 md:block">
				{#if ledfx.system}
					<a
						href={href({ name: 'about' })}
						class="block rounded-md px-3 py-1 text-xs text-muted-foreground tabular-nums hover:text-foreground"
					>
						{m.shared_ledfx_version({ version: ledfx.system.version })}
						<span class="block min-h-4 text-primary-strong">
							{newer && m.app_shell_newer({ version: newer.version })}
						</span>
					</a>
				{/if}
			</div>
		</div>
	</header>
{/snippet}

<div
	class={[
		'flex min-h-dvh flex-col md:flex-row',
		isLive && 'dark bg-background text-foreground scheme-dark'
	]}
>
	{#if !isLive}{@render menu()}{/if}
	<main class={['min-w-0 flex-1', !isLive && 'pb-20 md:pb-0']}>
		<!-- It lies over the page, which can't be used meanwhile. -->
		<div role="status" class="sticky top-0 z-20 h-0">
			{#if ledfx.loaded && ledfx.isAway}
				<p class="bg-primary banner text-primary-foreground"><UpdateAway /></p>
			{/if}
		</div>
		<!-- It is there before its text, so that a screen reader hears it. -->
		<div role="status" inert={ledfx.loaded && ledfx.isAway}>
			<ByItself
				bind:this={lines[0]}
				when={ledfx.loaded && !!wrong}
				says={wrong?.text}
				isBad
				action={wrong?.help && {
					label: wrong.help.label,
					onClick: () => goTo(wrong.help!.page)
				}}
			>
				<p class="bg-destructive/15 banner text-destructive">
					{wrong?.text}
					{#if wrong?.help}
						<a href={href(wrong.help.page)} class="underline underline-offset-4">
							{wrong.help.label}
						</a>
					{/if}
				</p>
			</ByItself>
			<ByItself
				bind:this={lines[1]}
				when={ledfx.loaded && saysOff}
				says={router.current.name === 'lights' ? undefined : offText}
				stays
				action={{
					label: m.lights_off_undo(),
					onClick: () => void attempt(m.lights_off_cant_undo(), () => ledfx.api.setLightsOff(false))
				}}
			>
				<div
					bind:this={offLine}
					class="flex flex-wrap items-center justify-center gap-x-4 gap-y-2 bg-muted banner"
				>
					<!-- The previews go on: they show what runs, not what is lit. -->
					<p>{offText}</p>
					{#if router.current.name !== 'lights'}<LightsOffButton size="sm" />{/if}
				</div>
			</ByItself>
			{#if ledfx.loaded && !isLive}<RecordingNotice bind:this={lines[2]} />{/if}
		</div>
		<ReloadNotice />
		{#if ledfx.loaded && !isLive}<UpdateNotice />{/if}
		<UpdateDone />
		<div class={['mx-auto max-w-[96rem] px-4', !isLive && 'py-4 md:p-6 lg:p-8']}>
			{#if ledfx.loaded}
				<!-- Without a connection a control would do nothing, so none can be used. -->
				<div inert={ledfx.isAway} class={[ledfx.isAway && 'opacity-60']}>
					{@render children()}
				</div>
			{:else if ledfx.isAway || ledfx.error || isLate}
				<div class="grid min-h-[60dvh] place-content-center justify-items-center gap-2 text-center">
					<BrandMark large class="mb-2 size-16" />
					<h1 class="text-xl font-semibold">{m.app_shell_no_answer()}</h1>
					<p class="max-w-prose text-sm text-muted-foreground">
						{ledfx.error ?? m.app_shell_no_answer_about()}
					</p>
				</div>
			{:else}
				<div class="grid shows-late gap-4 sm:grid-cols-2 xl:grid-cols-3">
					<span class="sr-only">{m.shared_loading()}</span>
					{#each { length: 3 }, i (i)}<Skeleton class="h-44 rounded-xl" />{/each}
				</div>
			{/if}
		</div>
	</main>
</div>

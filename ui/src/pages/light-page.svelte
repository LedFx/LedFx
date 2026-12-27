<script lang="ts">
	import { tick } from 'svelte';
	import { MediaQuery } from 'svelte/reactivity';
	import ChevronLeftIcon from '@lucide/svelte/icons/chevron-left';
	import MaximizeIcon from '@lucide/svelte/icons/maximize';
	import SlidersIcon from '@lucide/svelte/icons/sliders-horizontal';
	import WandIcon from '@lucide/svelte/icons/wand-sparkles';
	import { type VirtualId } from '$lib/api/types';
	import { copyAndTell } from '$lib/clipboard';
	import EffectPicker from '$lib/components/effect-picker.svelte';
	import EffectSettings from '$lib/components/effect-settings.svelte';
	import FrameRate from '$lib/components/frame-rate.svelte';
	import IconButton from '$lib/components/icon-button.svelte';
	import LightPreview from '$lib/components/light-preview.svelte';
	import LightSwitch from '$lib/components/light-switch.svelte';
	import MoreMenu from '$lib/components/more-menu.svelte';
	import DraftNote from '$lib/components/draft-note.svelte';
	import DeskSwitch from '$lib/components/desk-switch.svelte';
	import OnScreenNote from '$lib/components/on-screen-note.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import PartHead from '$lib/components/part-head.svelte';
	import RemoveLight from '$lib/components/remove-light.svelte';
	import StatusText from '$lib/components/status-text.svelte';
	import Switcher from '$lib/components/switcher.svelte';
	import { Button } from '$lib/components/ui/button';
	import { onScreenOnly } from '$lib/on-screen';
	import { m } from '$lib/paraglide/messages.js';
	import { partOf } from '$lib/parts';
	import { goTo, href } from '$lib/router.svelte';
	import { attempt } from '$lib/state/attempt';
	import { watchDialog } from '$lib/state/open-dialogs';
	import { inWords, listed } from '$lib/text';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { tellSwitchedOff, tookOver, whyOff } from '$lib/switched-off';
	import NotFoundPage from './not-found-page.svelte';

	let { id }: { id: VirtualId } = $props();
	const ledfx = useLedFx();

	const light = $derived(ledfx.virtual(id));
	const other = $derived(light && tookOver(light, ledfx.virtuals));
	const summary = $derived.by(() => {
		if (!light) return '';
		const devices = ledfx.devicesOf(light).map(({ name }) => name);
		if (light.segments.some((part) => ledfx.isMissing(part))) devices.push(m.light_page_missing());
		const count = light.led_count;
		const names = listed(devices);
		return names ? m.light_page_pixels_on({ count, devices: names }) : m.shared_pixels({ count });
	});

	const offline = $derived(light ? ledfx.devicesOf(light).filter(({ online }) => !online) : []);
	const onScreen = $derived(light && onScreenOnly(ledfx, light));

	/** A part of the effect that is open in place, such as the mask of a Blender. */
	let opened = $state.raw<{ type: string; key: string }>();
	const part = $derived.by(() => {
		if (!light?.effect || light.effect.type !== opened?.type) return;
		const field = ledfx.effectFields(opened.type).find(({ key }) => key === opened?.key);
		return field && partOf(ledfx, light, field);
	});
	const isOpen = $derived(!!part);
	/** Whose effects and settings are shown. The large picture is always the light's own. */
	const shown = $derived(part?.light ?? light);
	$effect(() => {
		// Another effect runs, or the part's light is gone: it doesn't come back by itself.
		if (opened && !isOpen) opened = undefined;
	});
	$effect(() => {
		if (isOpen) return watchDialog(() => void closePart());
	});

	let starting = $state<string>();
	/** A device's own light, and those for its parts, go with the device. */
	const canRemove = $derived(!!light && !light.device_id && !light.auto_generated);
	let removing = $state(false);
	/** On a phone, one of the two shows at a time. */
	const PANELS = [
		{ key: 'effects', label: m.shared_effects() },
		{ key: 'settings', label: m.light_page_settings() }
	] as const;
	type Panel = (typeof PANELS)[number]['key'];
	let panel = $state<Panel>('effects');
	const oneAtATime = new MediaQuery('width < 64rem');
	let panels = $state<HTMLElement>();
	/** How far the page was scrolled in the effects, for whoever comes back to try the next one. */
	let placeInEffects = 0;

	async function show(next: Panel) {
		if (next === panel) return;
		if (next === 'settings') placeInEffects = window.scrollY;
		panel = next;
		await tick();
		if (next === 'settings') goToStart();
		else if (oneAtATime.current) window.scrollTo(0, placeInEffects);
	}
	function goToStart() {
		if (!oneAtATime.current || !panels) return;
		const start = window.scrollY + panels.getBoundingClientRect().top;
		// Never further down than it was: the page's header stays in sight if it was.
		window.scrollTo(0, Math.min(window.scrollY, start));
	}

	let settings = $state<HTMLElement>();
	async function goToSettings() {
		await show('settings');
		settings?.focus({ preventScroll: oneAtATime.current });
	}

	let head = $state<PartHead>();
	async function openPart(key: string) {
		opened = { type: light!.effect!.type, key };
		await tick();
		placeInEffects = 0;
		settings?.scrollTo(0, 0);
		goToStart();
		head?.focus();
	}
	async function closePart() {
		const key = opened!.key;
		opened = undefined;
		panel = 'settings';
		placeInEffects = 0;
		await tick();
		const row = settings?.querySelector<HTMLElement>(`[data-part="${CSS.escape(key)}"]`);
		row?.focus({ preventScroll: true });
		// On a phone the picture covers the top of the page.
		row?.scrollIntoView({ block: oneAtATime.current ? 'center' : 'nearest' });
	}

	const hasMouse = new MediaQuery('pointer: fine');
	function fillScreen() {
		// An iPhone can't: there the picture fills the window.
		document.documentElement.requestFullscreen?.().catch(() => {});
		goTo({ name: 'full-screen', id }, { replace: true });
	}
	const copyLink = () =>
		copyAndTell(new URL(href({ name: 'full-screen', id }), location.href).href);

	async function start(type: string) {
		starting = type;
		const started = await attempt(
			m.shared_not_started({ name: ledfx.effectName(type) }),
			async () => tellSwitchedOff(ledfx, await ledfx.api.startEffect(shown!.id, type))
		);
		starting = undefined;
		if (started) await show('settings');
	}
</script>

<!-- With a keyboard there are more effects before the settings than anybody wants to pass. -->
{#snippet skip()}
	{#if shown?.effect}
		<Button size="sm" class="absolute top-1 left-1 z-10 not-focus:sr-only" onclick={goToSettings}>
			{m.light_page_skip()}
		</Button>
	{/if}
{/snippet}

{#snippet back()}
	<button
		type="button"
		class="-ml-1 inline-flex min-h-10 min-w-0 items-center gap-1 text-sm text-muted-foreground hover:text-foreground lg:min-h-0"
		aria-label={m.light_page_back({ name: ledfx.effectName(light!.effect!.type) })}
		onclick={closePart}
	>
		<ChevronLeftIcon class="size-4 shrink-0" aria-hidden="true" />
		<span class="truncate">{ledfx.effectName(light!.effect!.type)}</span>
	</button>
{/snippet}

{#if light && shown}
	<PageHeader
		back={{ to: href({ name: 'lights' }), label: m.page_lights() }}
		title={light.name}
		{summary}
	>
		{#if offline.length > 0}
			<StatusText
				tone="bad"
				text={offline.length < 3
					? m.light_page_offline({
							count: offline.length,
							names: inWords(offline.map(({ name }) => m.shared_quoted({ name })))
						})
					: m.shared_devices_offline({ count: offline.length })}
			/>
		{/if}
		<Button
			variant="ghost"
			size="lg"
			class="text-muted-foreground"
			href={href({ name: 'light-settings', id })}
		>
			<SlidersIcon />{m.shared_light_settings()}
		</Button>
		{#if light.dmx_mapped}
			<DeskSwitch
				of={light.name}
				isPaused={light.dmx_paused}
				pause={(paused) => ledfx.api.setLightDeskPaused(id, paused)}
			/>
		{/if}
		<LightSwitch {light} />
		<MoreMenu
			name={light.name}
			{copyLink}
			remove={canRemove ? () => (removing = true) : undefined}
		/>
	</PageHeader>
	{#if canRemove}<RemoveLight bind:open={removing} {light} />{/if}
	{#if onScreen}<OnScreenNote device={onScreen} />{/if}
	{#if other}
		<p class="mb-4 max-w-prose text-sm">
			{whyOff(light.off_because!.reason, other.name)}
			{m.light_page_switch_on({ name: other.name })}
		</p>
	{/if}

	<!-- When what stays at the top grows, the browser would scroll along, and so put it over the rest. -->
	<div
		bind:this={panels}
		class="grid gap-2 max-lg:[overflow-anchor:none] lg:grid-cols-[minmax(0,1fr)_22rem] lg:gap-6 xl:grid-cols-[minmax(0,1fr)_25rem]"
	>
		<div class="contents lg:block">
			<!-- The preview stays in sight while you scroll through the settings on a phone. -->
			<div
				class="sticky top-0 z-10 -mx-4 bg-background px-4 pb-3 md:mx-0 md:px-0 lg:static lg:pb-6"
			>
				<!-- svelte-ignore a11y_no_static_element_interactions (the button does the same) -->
				<div class="relative" ondblclick={() => light.active && hasMouse.current && fillScreen()}>
					<LightPreview {light} large />
					{#if light.active}
						<IconButton
							label={m.light_page_full_screen()}
							icon={MaximizeIcon}
							class="absolute top-2 right-2 size-10 text-stage-foreground md:size-8"
							onclick={fillScreen}
						/>
					{/if}
				</div>
				<DraftNote {light} />
				<FrameRate light={id} />
				{#if part}
					<div class="mt-2 -mb-2 flex items-center justify-between gap-4 lg:hidden">
						{@render back()}
						<span class="truncate text-sm font-medium">{part.label}</span>
					</div>
				{/if}
				<Switcher
					bind:value={() => panel, show}
					label={m.light_page_show()}
					options={PANELS}
					class="mt-3 lg:hidden"
				/>
			</div>
			<section
				aria-label={m.shared_effects()}
				class={['relative', panel !== 'effects' && 'max-lg:hidden']}
			>
				<h2 class={part ? 'mb-3 font-medium wrap-anywhere' : 'sr-only'}>
					{part ? m.light_page_effects_for({ name: shown.name }) : m.shared_effects()}
				</h2>
				{@render skip()}
				<Button
					variant="outline"
					size="lg"
					class="mb-3"
					href={href({ name: 'own-effects', id: shown.id })}
				>
					<WandIcon />{m.light_page_own_effect()}
				</Button>
				{#key shown.id}
					<EffectPicker
						effects={ledfx.effectTypes}
						current={shown.effect?.type}
						{starting}
						onchoose={start}
						next={skip}
					/>
				{/key}
			</section>
		</div>

		<section
			bind:this={settings}
			tabindex="-1"
			aria-label={m.light_page_settings()}
			class={[
				'h-fit panel p-4 lg:sticky lg:top-8 lg:max-h-[calc(100dvh-4rem)] lg:overflow-y-auto lg:p-5',
				panel !== 'settings' && 'max-lg:hidden'
			]}
		>
			{#if part}
				<div class="mb-3 max-lg:hidden">{@render back()}</div>
				<PartHead bind:this={head} {part} />
			{/if}
			{#if shown.effect}
				{#key `${shown.id} ${shown.effect.type}`}
					<EffectSettings
						light={shown}
						effect={shown.effect}
						onopen={part ? undefined : openPart}
					/>
				{/key}
			{:else}
				<p class="text-sm text-muted-foreground">{m.light_page_no_effect()}</p>
			{/if}
		</section>
	</div>
{:else}
	<NotFoundPage />
{/if}

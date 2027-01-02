<script module lang="ts">
	import { SvelteMap } from 'svelte/reactivity';
	import type { VirtualId } from '$lib/api/types';

	/** Which lights have had a Blender, as far as LedFx told. Kept, so that Back finds the page as it was. */
	const hadBlender = new SvelteMap<VirtualId, boolean>();
</script>

<script lang="ts">
	import { tick } from 'svelte';
	import { MediaQuery } from 'svelte/reactivity';
	import ChevronLeftIcon from '@lucide/svelte/icons/chevron-left';
	import MaximizeIcon from '@lucide/svelte/icons/maximize';
	import SlidersIcon from '@lucide/svelte/icons/sliders-horizontal';
	import WandIcon from '@lucide/svelte/icons/wand-sparkles';
	import type { EffectRecipe, EffectType } from '$lib/api/types';
	import { BLENDER } from '$lib/builder/from-blender';
	import BlendTwoEffects from '$lib/components/blend-two-effects.svelte';
	import ByItself from '$lib/components/by-itself.svelte';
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
	import PlaceLeds from '$lib/components/place-leds.svelte';
	import RemoveLight from '$lib/components/remove-light.svelte';
	import Switcher from '$lib/components/switcher.svelte';
	import { Button } from '$lib/components/ui/button';
	import { copyLinkTo, fillScreen } from '$lib/full-screen';
	import { rowsOf } from '$lib/layout/layout';
	import { onScreenOnly } from '$lib/on-screen';
	import { m } from '$lib/paraglide/messages.js';
	import { partOf } from '$lib/parts';
	import { href } from '$lib/router.svelte';
	import { attempt } from '$lib/state/attempt';
	import { watchDialog } from '$lib/state/open-dialogs';
	import { freeName, inWords, listed } from '$lib/text';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { tellSwitchedOff, tookOver, whyOff } from '$lib/switched-off';
	import NotFoundPage from './not-found-page.svelte';

	let { id }: { id: VirtualId } = $props();
	const ledfx = useLedFx();

	const light = $derived(ledfx.virtual(id));
	const other = $derived(light && tookOver(light, ledfx.virtuals));
	const offBecause = $derived(other && whyOff(light!.off_because!.reason, other.name));
	const summary = $derived.by(() => {
		if (!light) return '';
		const devices = ledfx.devicesOf(light).map(({ name }) => name);
		if (light.segments.some((part) => ledfx.isMissing(part))) devices.push(m.light_page_missing());
		const count = light.led_count;
		const names = listed(devices);
		return names ? m.light_page_pixels_on({ count, devices: names }) : m.shared_pixels({ count });
	});

	const offline = $derived(light ? ledfx.devicesOf(light).filter(({ online }) => !online) : []);
	const trouble = $derived.by(() => {
		const count = offline.length;
		if (count === 0) return;
		if (count > 2) return m.shared_devices_offline({ count });
		const names = inWords(offline.map(({ name }) => m.shared_quoted({ name })));
		return m.light_page_offline({ count, names });
	});
	const onScreen = $derived(light && onScreenOnly(ledfx, light));
	/** Nothing runs on it yet, and to LedFx it is a strip. */
	const hasToPlace = $derived(
		!!light &&
			!light.effect &&
			light.led_count > 1 &&
			rowsOf(light) === 1 &&
			light.config.mapping !== 'copy'
	);

	/** A part of the effect that is open in place, such as the mask of a Blender. */
	let opened = $state.raw<{ type: string; key: string }>();
	const part = $derived.by(() => {
		if (!light?.effect || light.effect.type !== opened?.type) return;
		return partOf(ledfx, light, opened.key);
	});
	const isOpen = $derived(!!part);
	/** What the effects and settings on this page are for. The large picture is always the light's own. */
	const place = $derived(part?.place ?? { light: id });
	const placeKey = $derived(JSON.stringify(place));
	const shown = $derived(part?.light ?? light);
	const running = $derived(part ? part.effect : light?.effect);
	const shownId = $derived(shown?.id);
	$effect.pre(() => {
		if (shownId && running?.type === BLENDER) hadBlender.set(shownId, true);
	});
	$effect(() => {
		const light = shownId;
		if (!light) return;
		const tell = (had: boolean) => hadBlender.set(light, had || !!hadBlender.get(light));
		ledfx.api.effectsBefore(light).then(
			(types) => tell(types.includes(BLENDER)),
			() => tell(false)
		);
	});
	const blender = $derived(ledfx.effectType(BLENDER));
	const blenderPresets = $derived(blender && ledfx.presetsOf(BLENDER));
	/**
	 * Whoever had a Blender here, or has a preset of their own for it, can go back to it. undefined: LedFx
	 * hasn't told yet.
	 */
	const offersBlender = $derived.by(() => {
		if (!shownId || !blenderPresets || hadBlender.get(shownId)) return true;
		const hasOwn = blenderPresets.list.some(({ builtin }) => !builtin);
		return hasOwn || (blenderPresets.isRead && hadBlender.has(shownId) ? false : undefined);
	});
	const offers = ({ id, usableAsPart, onlyAsPart }: EffectType) =>
		part?.isOwn ? usableAsPart : !onlyAsPart && (id !== BLENDER || offersBlender);
	const effects = $derived(ledfx.effectTypes.filter(offers));
	const recipes = ledfx.api.effectRecipes();
	$effect(() => {
		// Another effect runs, or the part's light is gone: it doesn't come back by itself.
		if (opened && !isOpen) opened = undefined;
	});
	$effect(() => {
		if (isOpen) return watchDialog(() => void closePart({ byBack: true }));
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
		if (next === 'settings' && oneAtATime.current) goToStart();
		else if (oneAtATime.current) window.scrollTo(0, placeInEffects);
	}
	function goToStart() {
		if (!panels) return;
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
	let effectsTitle = $state<HTMLElement>();
	async function openPart(key: string) {
		opened = { type: light!.effect!.type, key };
		// One without an effect has no settings yet.
		if (!running) panel = 'effects';
		await tick();
		placeInEffects = 0;
		settings?.scrollTo(0, 0);
		goToStart();
		if (running) head?.focus();
		else effectsTitle?.focus({ preventScroll: oneAtATime.current });
	}
	async function closePart({ byBack = false } = {}) {
		const key = opened!.key;
		opened = undefined;
		panel = 'settings';
		placeInEffects = 0;
		await tick();
		const row = settings?.querySelector<HTMLElement>(`[data-part="${CSS.escape(key)}"]`);
		row?.focus({ preventScroll: true });
		// On a phone the picture covers the top of the page.
		const bringIntoView = () =>
			row?.scrollIntoView({ block: oneAtATime.current ? 'center' : 'nearest' });
		bringIntoView();
		// The router takes the step back, and then the browser scrolls to where the page was before it.
		if (byBack) {
			const again = () => requestAnimationFrame(bringIntoView);
			window.addEventListener('popstate', again, { once: true });
		}
	}

	const hasMouse = new MediaQuery('pointer: fine');
	const picture = $derived({ name: 'full-screen', id } as const);

	const start = (type: string) => run(type, ledfx.effectName(type), async () => type);
	/** As a new effect of one's own. */
	async function startCopy({ id, name, definition }: EffectRecipe) {
		if (starting) return; // a second press would save a second one
		await run(id, name, () => {
			const taken = [...ledfx.effectTypes, ...ledfx.savedEffects].map((each) => each.name);
			return ledfx.api.addSavedEffect(freeName(name, taken), definition);
		});
	}
	async function run(what: string, name: string, typeOf: () => Promise<string>) {
		starting = what;
		const started = await attempt(m.shared_not_started({ name }), async () =>
			tellSwitchedOff(ledfx, await ledfx.api.startEffect(place, await typeOf()))
		);
		starting = undefined;
		if (started) await show('settings');
	}
</script>

<!-- With a keyboard there are more effects before the settings than anybody wants to pass. -->
{#snippet skip()}
	{#if running}
		<Button size="sm" class="absolute top-1 left-1 z-10 not-focus:sr-only" onclick={goToSettings}>
			{m.light_page_skip()}
		</Button>
	{/if}
{/snippet}

{#snippet blend()}
	<BlendTwoEffects {recipes} onchoose={startCopy} />
{/snippet}

{#snippet back()}
	<button
		type="button"
		class="-ml-1 inline-flex min-h-10 min-w-0 items-center gap-1 text-sm text-muted-foreground hover:text-foreground lg:min-h-0"
		aria-label={m.light_page_back({ name: ledfx.effectName(light!.effect!.type) })}
		onclick={() => closePart()}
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
		{trouble}
	>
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
			copyLink={() => copyLinkTo(picture)}
			remove={canRemove ? () => (removing = true) : undefined}
		/>
	</PageHeader>
	{#if canRemove}<RemoveLight bind:open={removing} {light} />{/if}
	{#if onScreen}<OnScreenNote device={onScreen} />{/if}
	<ByItself when={!!other} says={offBecause}>
		<p class="mb-4 max-w-prose text-sm">
			{offBecause}
			{m.light_page_switch_on({ name: other?.name ?? '' })}
		</p>
	</ByItself>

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
				<div
					class="relative"
					ondblclick={() => light.active && hasMouse.current && fillScreen(picture)}
				>
					<LightPreview {light} large />
					{#if light.active}
						<IconButton
							label={m.light_page_full_screen()}
							icon={MaximizeIcon}
							class="absolute top-2 right-2 size-10 text-stage-foreground md:size-8"
							onclick={() => fillScreen(picture)}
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
				<h2
					bind:this={effectsTitle}
					tabindex="-1"
					class={part ? 'mb-3 font-medium wrap-anywhere' : 'sr-only'}
				>
					{part
						? m.light_page_effects_for({ name: part.isOwn ? part.label : shown.name })
						: m.shared_effects()}
				</h2>
				{@render skip()}
				<!-- For whoever has just added a device. Most have a strip, and choose an effect. -->
				<ByItself when={hasToPlace}>
					<div class="mb-3"><PlaceLeds {id} /></div>
				</ByItself>
				{#if !part?.isOwn}
					<Button
						variant="outline"
						size="lg"
						class="mb-3"
						href={href({ name: 'own-effects', id: shown.id })}
					>
						<WandIcon />{m.light_page_own_effect()}
					</Button>
				{/if}
				{#key placeKey}
					<!-- An effect that came later would move the others. -->
					{#if part?.isOwn || offersBlender !== undefined}
						<EffectPicker
							{effects}
							current={running?.type}
							{starting}
							onchoose={start}
							next={skip}
							replaced={blender && !part?.isOwn && !offersBlender
								? { effect: blender, by: blend }
								: undefined}
						/>
					{/if}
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
			{#if running}
				{#key `${placeKey} ${running.type}`}
					<EffectSettings
						light={shown}
						effect={running}
						part={part?.isOwn ? part : undefined}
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

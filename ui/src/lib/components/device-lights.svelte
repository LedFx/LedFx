<!-- What a device shows, live, and which of its LEDs each light uses. For a device that lights share. -->
<script lang="ts">
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import MaximizeIcon from '@lucide/svelte/icons/maximize';
	import { untrack } from 'svelte';
	import { MediaQuery } from 'svelte/reactivity';
	import type { Device, Virtual } from '$lib/api/types';
	import { lightsWithAll, rangesOf, sayClash, sayShare, sayWhere } from '$lib/device-lights';
	import { fillScreen } from '$lib/full-screen';
	import {
		gridOf,
		lanesOf,
		partOf,
		stretchesIn,
		unusedOf,
		usesOf,
		type Stretch,
		type Use
	} from '$lib/layout/device-lights';
	import { lengthOf, pathOver } from '$lib/layout/layout';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import DevicePreview from './device-preview.svelte';
	import IconButton from './icon-button.svelte';
	import LightChip from './light-chip.svelte';
	import { isLit } from './light-preview.svelte';
	import PageSection from './page-section.svelte';
	import SteadyText from './steady-text.svelte';

	let { device }: { device: Device } = $props();
	const ledfx = useLedFx();

	const lights = $derived(ledfx.lightsOn(device));
	const grid = $derived(gridOf(device, lights));
	const own = $derived(lights.find(({ device_id }) => device_id === device.id));
	/** It stays where it is when it goes on or off: its place changes with the next visit. */
	const hasOwn = untrack(() => !!own?.active);
	const uses = $derived(usesOf(device, grid, lights, hasOwn));
	const lanes = $derived(lanesOf(uses));
	const unused = $derived(unusedOf(grid, uses));
	/** The device's own light, if it isn't among them: it was off when the page opened. */
	const ownLight = $derived(uses.some(({ light }) => light === own) ? undefined : own);
	const share = $derived(sayShare(grid, uses, device.pixels, ownLight));
	/** While a light with all LEDs is on, the first sentence says it. That moves nothing either. */
	const hasClash = untrack(() => !lightsWithAll(uses, ownLight).some(({ active }) => active));
	const clash = $derived(hasClash ? sayClash(grid, uses) : undefined);
	/** Which part of each light over several devices this one is. */
	const parts = $derived(
		lights.flatMap((light) => {
			const where = partOf(device, light);
			return where ? [{ light, where }] : [];
		})
	);

	const showsPicture = $derived(lights.some(isLit));
	const hasMouse = new MediaQuery('pointer: fine');
	const fill = () => fillScreen({ name: 'device-full-screen', id: device.id });

	const isMatrix = $derived(grid.down > 1);
	/** A light goes along the LEDs of a strip, or down the rows of a matrix. */
	const units = $derived(isMatrix ? grid.down : grid.across);

	// All in pixels.
	const BETWEEN = 2;
	const STRIP_PADDING = 32;
	const PICTURE = 144;
	/** The picture of a matrix with its padding, and that of the lights beside it. */
	const NOT_BESIDE = 204;
	/** Enough for a finger. */
	const LEAST_HEIGHT = 40;

	let width = $state(0);
	/** How wide each light has to be for its name. */
	const needed = $state<Record<string, number>>({});
	const lengthIn = (room: number, stretch: Stretch) => (lengthOf(stretch) / units) * room - BETWEEN;
	const allFit = (fits: (stretch: Stretch, needs: number) => boolean) =>
		uses.every(({ light, places }) =>
			stretchesIn(grid, places).every((stretch) => fits(stretch, needed[light.id] ?? 0))
		);
	/** A name that is cut says nothing. Then all lights have a number, and the names are below. */
	const areNamed = $derived(
		allFit((stretch, needs) => needs <= lengthIn(width - STRIP_PADDING, stretch))
	);
	const areBeside = $derived(
		grid.down >= grid.across &&
			uses.every(({ where }) => where.kind === 'rows') &&
			allFit(
				(stretch, needs) =>
					lengthIn(PICTURE, stretch) >= LEAST_HEIGHT &&
					needs <= (width - NOT_BESIDE) / lanes.length - BETWEEN
			)
	);

	const laneHeight = $derived(areNamed ? 54 : 34);
	function placeOf(stretch: Stretch, lane: number): string {
		const start = `${(stretch.start / units) * 100}%`;
		const length = `calc(${(lengthOf(stretch) / units) * 100}% - ${BETWEEN}px)`;
		if (!isMatrix) return `left:${start};width:${length};top:${lane * laneHeight}px`;
		const left = `${(lane / lanes.length) * 100}%`;
		return `top:${start};height:${length};left:${left};width:calc(${100 / lanes.length}% - ${BETWEEN}px)`;
	}
	const linkTo = (light: Virtual) => href({ name: 'light', id: light.id });
	/** The page has this link already. It is for those who press what they see. */
	const again = { tabindex: -1, 'aria-hidden': true } as const;
	/** What there is room for within its border: the dot takes 14, and a digit 8, or 6.4 if it is small. */
	const roomFor = (stretch: Stretch, number: string) => {
		const room = lengthIn(width - STRIP_PADDING, stretch) - 2;
		return { dot: room >= 14 + 8 * number.length + 4, number: room >= 6.4 * number.length };
	};
</script>

{#snippet picture(size: { large?: boolean; slim?: boolean })}
	<!-- svelte-ignore a11y_no_static_element_interactions (the button does the same) -->
	<div ondblclick={() => showsPicture && hasMouse.current && fill()}>
		<DevicePreview {device} {grid} {...size} />
	</div>
{/snippet}

<!-- Not on the picture, as on a light's page: a strip is so low here that it would cover LEDs. -->
{#snippet fullScreen()}
	<IconButton
		label={m.light_page_full_screen()}
		icon={MaximizeIcon}
		class={['size-10 text-muted-foreground md:size-8', !showsPicture && 'invisible']}
		onclick={fill}
	/>
{/snippet}

{#snippet dot(light: Virtual)}
	<span class={['size-2 shrink-0 rounded-full', light.active ? 'bg-primary' : 'bg-input']}></span>
{/snippet}

{#snippet facts({ light, where }: Use)}
	<!-- Right below the LEDs, the numbers alone say it. -->
	{const text = $derived(where.kind === 'leds' ? rangesOf(where.stretches) : sayWhere(where))}
	<SteadyText others={[`${text} · ${m.light_chip_off()}`]}>
		{#if where.kind === 'leds'}
			<span aria-hidden="true">{text}</span>
			<span class="sr-only">{sayWhere(where)}</span>
		{:else}
			{text}
		{/if}
		{#if light.active}
			<span class="sr-only">{m.light_chip_on()}</span>
		{:else}
			<span aria-hidden="true">·</span>
			{m.light_chip_off()}
		{/if}
	</SteadyText>
{/snippet}

{#snippet named(use: Use)}
	{#if isMatrix}
		<span
			class="flex h-full flex-col justify-center rounded-md border border-input bg-card px-3 whitespace-nowrap group-hover:bg-accent"
		>
			<span class="flex items-center gap-2 text-sm">{@render dot(use.light)}{use.light.name}</span>
			<span class="pl-4 text-xs text-muted-foreground tabular-nums">{@render facts(use)}</span>
		</span>
	{:else}
		<span
			class="flex h-7 items-center justify-center gap-1.5 rounded-md border border-input bg-card px-2 text-sm whitespace-nowrap group-hover:bg-accent"
		>
			{@render dot(use.light)}{use.light.name}
		</span>
		<span
			class="mt-1 block text-center text-xs whitespace-nowrap text-muted-foreground tabular-nums"
		>
			{@render facts(use)}
		</span>
	{/if}
{/snippet}

{#snippet numbered(use: Use, stretch: Stretch)}
	{@const number = `${uses.indexOf(use) + 1}`}
	{@const room = roomFor(stretch, number)}
	<span
		class={[
			'flex h-7 items-center justify-center gap-1.5 overflow-hidden rounded-md border border-input bg-card tabular-nums group-hover:bg-accent',
			room.dot ? 'text-sm' : 'text-[0.6875rem]'
		]}
	>
		{#if room.dot}{@render dot(use.light)}{/if}
		{#if room.number}{number}{/if}
	</span>
{/snippet}

<!-- Each light at its LEDs. Lights on the same LEDs are beside each other. -->
{#snippet inPlace(content: typeof numbered, isListedBelow = false)}
	{#each stretchesIn(grid, unused) as stretch (stretch.start)}
		<div
			class={['absolute rounded-md border border-dashed border-input', !isMatrix && 'h-7']}
			style={placeOf(stretch, 0)}
		></div>
	{/each}
	<ul
		aria-label={m.shared_lights_on({ name: device.name })}
		aria-hidden={isListedBelow || undefined}
	>
		{#each uses as use (use.light.id)}
			{const lane = $derived(lanes.findIndex((each) => each.includes(use)))}
			{#each stretchesIn(grid, use.places) as stretch, i (stretch.start)}
				{const isAgain = $derived(isListedBelow || i > 0)}
				<li class="absolute" style={placeOf(stretch, lane)} aria-hidden={isAgain || undefined}>
					<a
						href={linkTo(use.light)}
						class="group block h-full rounded-md outline-offset-2"
						{...isAgain ? again : {}}
					>
						{@render content(use, stretch)}
					</a>
				</li>
			{/each}
		{/each}
	</ul>
{/snippet}

{#snippet alongStrip()}
	<div class="grid gap-3 px-4 py-3">
		<div class="relative" style:height="{lanes.length * laneHeight - 6}px">
			{@render inPlace(areNamed ? named : numbered, !areNamed)}
		</div>
		{#if !areNamed}
			<ul
				class="grid grid-cols-2 gap-x-4 sm:grid-cols-3"
				aria-label={m.shared_lights_on({ name: device.name })}
			>
				{#each uses as use, i (use.light.id)}
					<li class="min-w-0">
						<a
							href={linkTo(use.light)}
							class="grid min-h-10 grid-cols-[1.25rem_minmax(0,1fr)] content-center items-baseline rounded-md hover:bg-accent"
						>
							<span class="text-sm text-muted-foreground tabular-nums" aria-hidden="true">
								{i + 1}
							</span>
							<span class="truncate text-sm">{use.light.name}</span>
							<span class="col-start-2 text-xs text-muted-foreground tabular-nums">
								{@render facts(use)}
							</span>
						</a>
					</li>
				{/each}
			</ul>
		{/if}
	</div>
{/snippet}

<!-- For lights that have no place beside it, such as some of the columns. -->
{#snippet belowMatrix()}
	<ul aria-label={m.shared_lights_on({ name: device.name })}>
		{#each uses as use (use.light.id)}
			{const text = $derived(sayWhere(use.where))}
			<li class="flex items-center gap-4 border-t px-4 py-3">
				<svg
					viewBox="0 0 {grid.across} {grid.down}"
					class="size-10 shrink-0 rounded-sm bg-stage"
					aria-hidden="true"
				>
					<path
						d={pathOver(grid, (place) => use.places.has(place))}
						class={use.light.active ? 'fill-primary' : 'fill-stage-foreground'}
					/>
				</svg>
				<div class="flex min-w-0 flex-1 flex-wrap items-center justify-between gap-x-3 gap-y-1">
					<LightChip light={use.light} />
					<SteadyText
						class="text-sm text-muted-foreground tabular-nums sm:text-right"
						others={[`${text} · ${m.light_chip_off()}`]}
					>
						{text}
						<!-- The chip tells a screen reader. -->
						{#if !use.light.active}<span aria-hidden="true">· {m.light_chip_off()}</span>{/if}
					</SteadyText>
				</div>
			</li>
		{/each}
	</ul>
{/snippet}

<PageSection
	title={m.device_lights_which()}
	about={share.now}
	aboutOthers={share.others}
	actions={fullScreen}
>
	<div class="relative overflow-hidden panel">
		<div bind:clientWidth={width}>
			{#if !isMatrix}
				{@render picture({ slim: true })}
				{@render alongStrip()}
			{:else if areBeside}
				<div class="flex">
					<div class="shrink-0">{@render picture({ slim: true })}</div>
					<div class="relative my-4 mr-4 ml-3 flex-1">{@render inPlace(named)}</div>
				</div>
			{:else}
				<div class="bg-stage">{@render picture({ large: true })}</div>
				{@render belowMatrix()}
			{/if}
		</div>
		{#if parts.length > 0}
			<ul class="grid gap-1 border-t px-4 py-2.5 text-sm wrap-anywhere">
				{#each parts as { light, where } (light.id)}
					<li>
						<ParaglideMessage
							message={m.device_lights_part}
							inputs={{ name: light.name, where: sayWhere(where) }}
						>
							{#snippet link({ children })}
								<a href={href({ name: 'light-layout', id: light.id })} class="text-link">
									{@render children?.()}
								</a>
							{/snippet}
						</ParaglideMessage>
					</li>
				{/each}
			</ul>
		{/if}
		{#if clash}<p class="border-t px-4 py-2.5 text-sm wrap-anywhere">{clash}</p>{/if}
		{#if ownLight}
			{const inputs = $derived({ name: ownLight.name, count: device.pixels })}
			<p class="border-t px-4 py-2.5 text-sm wrap-anywhere">
				<SteadyText
					others={[m.device_lights_all_leds(inputs), m.device_lights_all_leds_on(inputs)]}
				>
					<ParaglideMessage
						message={ownLight.active ? m.device_lights_all_leds_on : m.device_lights_all_leds}
						{inputs}
					>
						{#snippet link({ children })}
							<a href={linkTo(ownLight)} class="text-link">{@render children?.()}</a>
						{/snippet}
					</ParaglideMessage>
				</SteadyText>
			</p>
		{/if}
		<!-- Only to see how wide each is. -->
		<div class="invisible absolute flex h-0" aria-hidden="true">
			{#each uses as use (use.light.id)}
				<div class="shrink-0" bind:offsetWidth={needed[use.light.id]}>{@render named(use)}</div>
			{/each}
		</div>
	</div>
</PageSection>

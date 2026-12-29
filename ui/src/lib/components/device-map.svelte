<!-- What a device gets, and which of its LEDs each light uses. Only for a device that lights share. -->
<script lang="ts">
	import type { Device, Virtual } from '$lib/api/types';
	import { pathOver, rowsOf } from '$lib/layout/layout';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import DevicePreview from './device-preview.svelte';
	import LightChip from './light-chip.svelte';
	import PageSection from './page-section.svelte';

	let { device }: { device: Device } = $props();
	const ledfx = useLedFx();

	type Stretch = { start: number; end: number };
	interface Use {
		light: Virtual;
		parts: Stretch[];
	}
	const all = $derived(ledfx.lightsOn(device));
	const own = $derived(all.find(({ device_id }) => device_id === device.id));
	const count = $derived(device.pixels);
	const rows = $derived(own ? rowsOf(own) : 1);
	const across = $derived(count / rows);
	const isMatrix = $derived(rows > 1);

	const stretchesOf = (has: (led: number) => boolean) => {
		const found: Stretch[] = [];
		for (let led = 0; led < count; led++) {
			if (!has(led)) continue;
			const last = found.at(-1);
			if (last?.end === led - 1) last.end = led;
			else found.push({ start: led, end: led });
		}
		return found;
	};
	const partsOf = (light: Virtual) => {
		const here = light.segments.filter(({ device_id }) => device_id === device.id);
		return stretchesOf((led) => here.some(({ start, end }) => start <= led && led <= end));
	};
	const has = (parts: Stretch[], led: number) =>
		parts.some(({ start, end }) => start <= led && led <= end);
	const isWhole = ([first]: Stretch[]) => first?.start === 0 && first.end === count - 1;

	/** Along the device. While the device's own light is off and has all LEDs, it says nothing about them. */
	const uses = $derived(
		all
			.map((light): Use => ({ light, parts: partsOf(light) }))
			.filter(({ parts }) => parts.length > 0)
			.filter(({ light, parts }) => light !== own || light.active || !isWhole(parts))
			.toSorted(
				(a, b) =>
					Number(isWhole(b.parts)) - Number(isWhole(a.parts)) ||
					a.parts[0]!.start - b.parts[0]!.start
			)
	);
	const unused = $derived(stretchesOf((led) => !uses.some(({ parts }) => has(parts, led))));
	const whole = $derived(uses.find(({ light, parts }) => light.active && isWhole(parts)));

	const bothOf = (a: Use, b: Use) => stretchesOf((led) => has(a.parts, led) && has(b.parts, led));
	/** Two parts on the same LEDs can't be on at once. */
	const pairs = $derived(
		uses.flatMap((a, i) =>
			uses.slice(i + 1).flatMap((b) => {
				if (isWhole(a.parts) || isWhole(b.parts)) return [];
				const both = bothOf(a, b);
				return both.length ? [{ a, b, both }] : [];
			})
		)
	);
	const rangesOf = (parts: Stretch[]) => {
		const wholeRows = parts.every(
			({ start, end }) => start % across === 0 && (end + 1) % across === 0
		);
		const by = isMatrix && wholeRows ? across : 1;
		const ranges = parts
			.map(({ start, end }) => [Math.floor(start / by) + 1, Math.floor(end / by) + 1])
			.map(([first, last]) => (first === last ? `${first}` : `${first}–\u2060${last}`))
			.join(', ');
		return { ranges, isRows: by > 1 };
	};
	const textOf = (parts: Stretch[]) => {
		const { ranges, isRows } = rangesOf(parts);
		return isRows ? m.device_map_rows({ ranges }) : m.device_map_leds({ ranges });
	};
	const withOff = (text: string, light: Virtual) =>
		light.active ? text : m.device_map_off({ ranges: text });

	const about = $derived.by(() => {
		const [first] = uses;
		const says = whole
			? m.device_map_whole({ name: whole.light.name, count })
			: uses.length === 1
				? m.device_map_one({
						name: first!.light.name,
						used: first!.parts.reduce((sum, { start, end }) => sum + end - start + 1, 0),
						count
					})
				: m.device_map_share({ lights: uses.length, count });
		return unused.length && uses.length > 1 && (isInRows || !isMatrix)
			? `${says} ${m.device_map_unused({ ranges: textOf(unused) })}`
			: says;
	});

	/** Lights on the same LEDs lie in lanes beside each other. */
	const lanes = $derived.by(() => {
		const found: Use[][] = [];
		for (const use of uses) {
			const free = found.find((lane) => lane.every((other) => !bothOf(use, other).length));
			if (free) free.push(use);
			else found.push([use]);
		}
		return found;
	});

	let width = $state(0);
	let fonts = $state(0);
	void document.fonts.ready.then(() => fonts++);
	const pen = document.createElement('canvas').getContext('2d')!;
	const widthOf = (text: string, px: number) => {
		pen.font = `${px}px "Geist Variable"`;
		return pen.measureText(text).width;
	};
	const BESIDE_NAME = 32; // its border, padding, dot and gap
	/** A name that is cut says nothing: then all have a number, and the names are below. */
	const namesFit = $derived.by(() => {
		void fonts;
		return uses.every(({ light, parts }) => {
			const { start, end } = parts[0]!;
			const room = ((end + 1 - start) / count) * width - 2;
			return (
				widthOf(light.name, 14) + BESIDE_NAME <= room &&
				widthOf(withOff(rangesOf(parts).ranges, light), 12) + 4 <= room
			);
		});
	});
	const numberOf = (use: Use) => uses.indexOf(use) + 1;
	const isInRows = $derived(isMatrix && uses.every(({ parts }) => rangesOf(parts).isRows));

	const placeOf = ({ start, end }: Stretch) =>
		`left:${(start / count) * 100}%;width:calc(${((end + 1 - start) / count) * 100}% - 2px)`;
	const placeDown = ({ start, end }: Stretch) =>
		`top:${(start / count) * 100}%;height:calc(${((end + 1 - start) / count) * 100}% - 2px)`;
</script>

{#snippet map(parts: Stretch[], look: 'on' | 'off' | 'unused')}
	<svg
		viewBox="0 0 {across} {rows}"
		class="size-10 shrink-0 rounded-sm bg-stage"
		aria-hidden="true"
	>
		<path
			d={pathOver({ across, down: rows }, (led) => has(parts, led))}
			class={{ on: 'fill-primary', off: 'fill-input', unused: 'fill-stage-foreground/25' }[look]}
		/>
	</svg>
{/snippet}

{#snippet dot(light: Virtual)}
	<span class={['size-2 shrink-0 rounded-full', light.active ? 'bg-primary' : 'bg-input']}></span>
{/snippet}

<!-- For lights that aren't whole rows of the matrix, so they have no place beside it. -->
{#snippet belowMatrix()}
	<ul>
		{#each uses as { light, parts } (light.id)}
			<li class="flex items-center gap-4 border-t px-4 py-3">
				{@render map(parts, light.active ? 'on' : 'off')}
				<div class="flex min-w-0 flex-1 items-center justify-between gap-3">
					<LightChip {light} />
					<span class="text-right text-sm text-muted-foreground tabular-nums">
						{withOff(textOf(parts), light)}
					</span>
				</div>
			</li>
		{/each}
		{#if unused.length > 0}
			<li class="flex items-center gap-4 border-t px-4 py-3">
				{@render map(unused, 'unused')}
				<div class="flex min-w-0 flex-1 items-center justify-between gap-3 text-sm">
					<span>{m.device_map_not_used()}</span>
					<span class="text-right text-muted-foreground tabular-nums">{textOf(unused)}</span>
				</div>
			</li>
		{/if}
	</ul>
{/snippet}

{#snippet alongStrip()}
	<div class="grid gap-1.5 px-4 py-3">
		<div class="grid gap-1.5" bind:clientWidth={width}>
			{#each lanes as lane, i (i)}
				<ul class={['relative', namesFit ? 'h-12' : 'h-7']}>
					{#each lane as use (use.light.id)}
						{#each use.parts as part, at (part.start)}
							<li class="absolute top-0" style={placeOf(part)}>
								<a
									href={href({ name: 'light', id: use.light.id })}
									class="group block outline-offset-2"
								>
									<span
										class="flex h-7 items-center justify-center gap-1.5 overflow-hidden rounded-md border border-input bg-card text-sm group-hover:bg-accent"
									>
										{@render dot(use.light)}
										{#if namesFit}
											<span class="whitespace-nowrap">{use.light.name}</span>
										{:else}
											<span class="tabular-nums">{numberOf(use)}</span>
										{/if}
									</span>
									{#if namesFit && at === 0}
										<span
											class="mt-1 block text-center text-xs whitespace-nowrap text-muted-foreground tabular-nums"
										>
											{withOff(rangesOf(use.parts).ranges, use.light)}
										</span>
									{/if}
								</a>
							</li>
						{/each}
					{/each}
					{#if i === 0 && !whole}
						{#each unused as part (part.start)}
							<li
								class="absolute top-0 h-7 rounded-md border border-dashed border-input"
								style={placeOf(part)}
								aria-hidden="true"
							></li>
						{/each}
					{/if}
				</ul>
			{/each}
		</div>
		{#if !namesFit}
			<ul class="grid grid-cols-2 gap-x-4 sm:grid-cols-3">
				{#each uses as use (use.light.id)}
					<li class="min-w-0">
						<a
							href={href({ name: 'light', id: use.light.id })}
							class="grid min-h-10 grid-cols-[1rem_minmax(0,1fr)] content-center items-baseline gap-x-1.5 rounded-md hover:bg-accent"
						>
							<span class="text-sm text-muted-foreground tabular-nums">{numberOf(use)}</span>
							<span class="truncate text-sm">{use.light.name}</span>
							<span class="col-start-2 text-xs text-muted-foreground tabular-nums">
								{withOff(rangesOf(use.parts).ranges, use.light)}
							</span>
						</a>
					</li>
				{/each}
			</ul>
		{/if}
	</div>
{/snippet}

{#snippet besideMatrix()}
	<div class="flex">
		<div class="shrink-0"><DevicePreview {device} slim /></div>
		<div class="my-4 mr-4 ml-3 flex min-w-0 flex-1 gap-1.5">
			{#each lanes as lane, i (i)}
				<ul class="relative min-w-0 flex-1">
					{#each lane as use (use.light.id)}
						{#each use.parts as part (part.start)}
							<li class="absolute inset-x-0" style={placeDown(part)}>
								<a
									href={href({ name: 'light', id: use.light.id })}
									class="flex h-full flex-col justify-center overflow-hidden rounded-md border border-input bg-card px-3 hover:bg-accent"
								>
									<span class="flex min-w-0 items-center gap-2 text-sm">
										{@render dot(use.light)}<span class="truncate">{use.light.name}</span>
									</span>
									<span class="truncate pl-4 text-xs text-muted-foreground tabular-nums">
										{withOff(textOf(use.parts), use.light)}
									</span>
								</a>
							</li>
						{/each}
					{/each}
				</ul>
			{/each}
		</div>
	</div>
{/snippet}

<PageSection title={m.device_map_heading()} {about}>
	<div class="overflow-hidden panel">
		{#if isInRows}
			{@render besideMatrix()}
		{:else if !isMatrix}
			<DevicePreview {device} slim />
			{@render alongStrip()}
		{:else}
			<div class="bg-stage"><DevicePreview {device} large /></div>
			{@render belowMatrix()}
		{/if}
		{#each pairs as { a, b, both } (`${a.light.id} ${b.light.id}`)}
			<p class="border-t px-4 py-2.5 text-sm">
				{m.device_map_shared({
					first: a.light.name,
					second: b.light.name,
					ranges: textOf(both)
				})}
			</p>
		{/each}
	</div>
</PageSection>

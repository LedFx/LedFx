<!-- How many parts, where one ends and the next begins, and what they are called. -->
<script lang="ts">
	import type { Virtual, VirtualId } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import * as Dialog from '$lib/components/ui/dialog';
	import { Input } from '$lib/components/ui/input';
	import { Label } from '$lib/components/ui/label';
	import {
		evenBorders,
		ledsIn,
		lengthsOf,
		moveBorder,
		partsOf,
		setLength,
		type Plan
	} from '$lib/layout/split';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { Submission } from '$lib/state/submission.svelte';
	import { isSameName } from '$lib/text';
	import BusyText from './busy-text.svelte';
	import ErrorText from './error-text.svelte';
	import NumberInput from './schema-form/number-input.svelte';
	import SplitPicture from './split-picture.svelte';

	let { light, plan, onclose }: { light: Virtual; plan: Plan; onclose: () => void } = $props();
	const ledfx = useLedFx();
	const uid = $props.id();
	const submission = new Submission();

	/** More rows of names than this are no help to anybody. */
	const MOST_PARTS = 32;
	const most = $derived(Math.min(MOST_PARTS, plan.units));

	let count = $state(2);
	let moved = $state.raw<number[]>();
	let typed = $state<Record<number, string>>({});
	let made = $state.raw<{ id: VirtualId; name: string }[]>();

	const borders = $derived(moved?.length === count - 1 ? moved : evenBorders(plan.units, count));
	const lengths = $derived(lengthsOf(borders, plan.units));
	const parts = $derived(partsOf(light, plan, borders));
	const names = $derived(
		lengths.map((_, i) => typed[i] ?? m.split_form_name({ light: light.name, number: i + 1 }))
	);
	const unit = $derived(plan.unit === 'row' ? m.split_form_rows() : m.split_form_leds());
	const lengthLabel = $derived(
		plan.unit === 'row' ? m.split_form_part_rows : m.split_form_part_leds
	);

	function problemOf(name: string, at: number): string | undefined {
		if (ledsIn(parts[at]!.segments) === 0) return m.split_form_no_leds();
		if (name.trim() === '') return m.split_form_no_name();
		const others = [...ledfx.namesOfLights, ...names.filter((_, i) => i !== at)];
		if (others.some((each) => isSameName(each, name))) return m.shared_name_taken();
	}
	// While they are being made, their own names are about to be taken.
	const problems = $derived(submission.busy ? [] : names.map(problemOf));

	function recount(value: number | null) {
		count = value!;
		moved = undefined;
	}

	async function save(event: SubmitEvent) {
		event.preventDefault();
		const lights = parts.map(({ config, segments }, i) => ({
			config: { ...config, name: names[i]!.trim() },
			segments
		}));
		await submission.run(async () => {
			const ids = await ledfx.api.addVirtuals(lights);
			made = ids.map((id, i) => ({ id, name: String(lights[i]!.config.name) }));
		});
	}
</script>

{#if made}
	<div class="grid gap-2">
		<p role="status">{m.split_form_made({ count: made.length })}</p>
		<ul class="divide-y rounded-lg border">
			{#each made as { id, name }, i (id)}
				<li>
					<a
						href={href({ name: 'light', id })}
						class="flex min-h-11 items-center px-3 font-medium hover:bg-accent focus-visible:bg-accent"
						{@attach (link) => {
							if (i === 0) link.focus();
						}}
					>
						{name}
					</a>
				</li>
			{/each}
		</ul>
	</div>
	<Dialog.Footer>
		<Button variant="outline" size="lg" onclick={onclose}>{m.action_close()}</Button>
	</Dialog.Footer>
{:else}
	<form onsubmit={save} class="contents">
		<div class="flex items-center justify-between gap-3">
			<Label for="{uid}-count">{m.split_form_count()}</Label>
			<NumberInput
				id="{uid}-count"
				value={count}
				min={2}
				max={most}
				step={1}
				keeps
				readonly={submission.busy}
				class="w-20"
				onchange={recount}
			/>
		</div>

		<SplitPicture
			{light}
			{plan}
			{lengths}
			{borders}
			onmove={(at, to) => (moved = moveBorder(borders, at, to, plan.units))}
		/>
		{#if light.config.mapping === 'copy' && light.segments.length > 1}
			<p class="text-muted-foreground">
				{m.split_form_copy()}
			</p>
		{/if}

		<ol class="grid gap-3">
			{#each lengths as length, i (i)}
				<li class="grid gap-1">
					<div class="flex items-center gap-2">
						<span class="w-4 shrink-0 text-muted-foreground" aria-hidden="true">{i + 1}</span>
						<Input
							aria-label={m.split_form_part_name({ number: i + 1 })}
							aria-describedby="{uid}-problem-{i}"
							aria-invalid={problems[i] ? true : undefined}
							autocomplete="off"
							class="min-w-0 flex-1"
							bind:value={() => names[i], (value) => (typed[i] = value ?? '')}
						/>
						<NumberInput
							aria-label={lengthLabel({ number: i + 1 })}
							value={length}
							min={1}
							max={plan.units - count + 1}
							step={1}
							class="w-16 shrink-0"
							onchange={(value) => (moved = setLength(borders, i, value ?? length, plan.units))}
						/>
						<span class="w-9 shrink-0 text-muted-foreground" aria-hidden="true">{unit}</span>
					</div>
					<div id="{uid}-problem-{i}" class="pl-6">
						<ErrorText message={problems[i]} />
					</div>
				</li>
			{/each}
		</ol>

		<ErrorText message={submission.problem} over={submission.over} />
		<Dialog.Footer>
			<Button variant="outline" size="lg" onclick={onclose}>{m.action_cancel()}</Button>
			<Button type="submit" size="lg" disabled={submission.busy || problems.some(Boolean)}>
				<BusyText
					busy={submission.busy}
					text={m.split_form_make({ count })}
					meanwhile={m.split_form_making()}
				/>
			</Button>
		</Dialog.Footer>
	</form>
{/if}

<!--
	A formula, typed. It is reported when typing pauses, and LedFx says what is wrong with it. The
	signals are buttons, since brackets and names are hard on a phone.
-->
<script lang="ts">
	import ErrorText from '../error-text.svelte';
	import { Button } from '$lib/components/ui/button';
	import { Input } from '$lib/components/ui/input';
	import { m } from '$lib/paraglide/messages.js';
	import type { FormulaProblem } from './types';

	interface Props {
		/** The setting it works out. */
		label: string;
		value: string;
		/** What it may name, offered as buttons. */
		names: readonly { id: string; name: string }[];
		/** The setting is shown as a percentage of this, and a formula is not. */
		percentOf?: number;
		onchange: (formula: string) => void;
		/** Why LedFx refused it. */
		refused?: FormulaProblem;
	}
	let { label, value, names, percentOf, onchange, refused }: Props = $props();
	const uid = $props.id();
	const PAUSE_MS = 500;

	// What is typed, until something else changes the value, such as undo.
	let text = $derived(value);
	// It is about the formula that LedFx got, not about what has been typed since.
	const problem = $derived(text === value ? refused : undefined);
	const at = $derived(problem?.position);

	let input = $state<HTMLInputElement | null>(null);
	let timer: ReturnType<typeof setTimeout> | undefined;

	/** Leaving the field, or pressing Enter, doesn't wait. */
	function report() {
		clearTimeout(timer);
		timer = undefined;
		if (text !== value) onchange(text);
	}
	function type(next: string) {
		text = next;
		clearTimeout(timer);
		timer = setTimeout(report, PAUSE_MS);
	}
	// Some browsers don't say that it is left when it goes.
	$effect(() => () => {
		if (timer) report();
	});

	function insert(name: string) {
		const field = input!;
		field.setRangeText(name, field.selectionStart ?? 0, field.selectionEnd ?? 0, 'end');
		field.focus();
		type(field.value);
	}
</script>

<div class="grid gap-2">
	<!-- Above the field, where an error below it can't push them away from a finger. -->
	<div class="flex flex-wrap gap-1.5" role="group" aria-label={m.formula_field_insert()}>
		{#each names as { id, name } (id)}
			<Button
				variant="outline"
				class="h-10 rounded-full px-3 md:h-7"
				aria-label={m.formula_field_insert_name({ name })}
				title={id}
				onpointerdown={(event) => event.preventDefault()}
				onclick={() => insert(id)}
			>
				{name}
			</Button>
		{/each}
	</div>
	<Input
		bind:ref={input}
		value={text}
		aria-label={m.formula_field_label({ label })}
		aria-invalid={problem ? true : undefined}
		aria-describedby={[problem && `${uid}-problem`, percentOf && `${uid}-percent`]
			.filter(Boolean)
			.join(' ') || undefined}
		autocomplete="off"
		autocapitalize="off"
		spellcheck="false"
		class="h-10 font-mono md:h-9"
		oninput={(event) => type(event.currentTarget.value)}
		onblur={report}
		onkeydown={(event) => event.key === 'Enter' && report()}
	/>
	{#if percentOf !== undefined}
		<p id="{uid}-percent" class="text-sm text-muted-foreground">
			{m.formula_field_percent({ value: percentOf })}
		</p>
	{/if}
	{#if problem}
		<div id="{uid}-problem" class="grid gap-1 text-sm">
			{#if at !== undefined}
				<!-- The place, for the eyes. The words below carry it for a screen reader. -->
				<p aria-hidden="true" class="font-mono break-all whitespace-pre-wrap">
					{text.slice(0, at)}<mark
						data-testid="at"
						class="rounded-xs bg-destructive/20 text-destructive underline decoration-wavy"
					>
						{text.slice(at, at + 1) || ' '}
					</mark>{text.slice(at + 1)}
				</p>
			{/if}
			<ErrorText
				message={at === undefined
					? problem.message
					: m.formula_field_at({ position: at + 1, reason: problem.message })}
			/>
		</div>
	{/if}
</div>

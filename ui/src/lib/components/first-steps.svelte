<!-- The first steps on the start page, until they are done or somebody closes them. -->
<script lang="ts">
	import CheckIcon from '@lucide/svelte/icons/check';
	import XIcon from '@lucide/svelte/icons/x';
	import { Button } from '$lib/components/ui/button';
	import { firstSteps } from '$lib/first-steps';
	import { focusTitle } from '$lib/focus';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { preferences } from '$lib/state/preferences.svelte';
	import IconButton from './icon-button.svelte';

	let { save }: { save: () => void } = $props();
	const ledfx = useLedFx();

	const steps = $derived(firstSteps(ledfx));
	const next = $derived(steps.findIndex((step) => !step.isDone));
</script>

{#if next >= 0 && !preferences.firstStepsClosed}
	<section aria-labelledby="first-steps" class="relative mb-6 panel p-4 md:p-5">
		<h2 id="first-steps" class="pr-10 text-lg font-semibold tracking-tight">
			{m.first_steps_title()}
		</h2>
		<ol class="mt-3 grid gap-2 text-sm">
			{#each steps as { title, isDone, action, to }, i (title)}
				<li class="flex min-h-9 flex-wrap items-center gap-x-3 gap-y-2">
					<span
						class={[
							'grid size-6 shrink-0 place-content-center rounded-full border text-xs tabular-nums',
							i === next && 'border-primary text-primary-strong'
						]}
						aria-hidden="true"
					>
						{#if isDone}<CheckIcon class="size-4" />{:else}{i + 1}{/if}
					</span>
					<span class={[isDone && 'text-muted-foreground', i === next && 'font-medium']}>
						{title}
						{#if isDone}<span class="sr-only">{m.first_steps_done()}</span>{/if}
					</span>
					{#if i === next}
						{#if to}
							<Button href={href(to)}>{action}</Button>
						{:else}
							<Button onclick={save}>{action}</Button>
						{/if}
					{/if}
				</li>
			{/each}
		</ol>
		<IconButton
			label={m.first_steps_close()}
			title={m.action_close()}
			icon={XIcon}
			class="absolute top-2 right-2 text-muted-foreground"
			onclick={() => {
				preferences.closeFirstSteps();
				void focusTitle();
			}}
		/>
	</section>
{/if}

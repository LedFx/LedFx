<!-- The first steps on the start page, until they are done or somebody closes them. -->
<script lang="ts">
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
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
	import TryOnScreen from './try-on-screen.svelte';

	interface Props {
		/** They open the dialogs, which stay when the steps are done. */
		save: () => void;
		make: () => void;
	}
	let { save, make }: Props = $props();
	const ledfx = useLedFx();

	const steps = $derived(firstSteps(ledfx));
	const isOver = $derived(steps.every(({ isDone, canWait }) => isDone || canWait));
	const next = $derived(
		steps.findIndex(({ isDone, isReady, canWait }) => !isDone && isReady && !canWait)
	);
	// For good: later the input can fail, or the only scene go, on a LedFx that is long in use.
	$effect(() => {
		if (isOver) preferences.closeFirstSteps();
	});
</script>

{#if !isOver && !preferences.firstStepsClosed}
	<section aria-labelledby="first-steps" class="relative mb-6 panel p-4 md:p-5">
		<h2 id="first-steps" class="pr-10 text-lg font-semibold tracking-tight">
			{m.first_steps_title()}
		</h2>
		<p class="pr-10 text-sm text-muted-foreground">
			<ParaglideMessage message={m.first_steps_about}>
				{#snippet link({ children })}
					<a href={href({ name: 'explore' })} class="text-link">{@render children?.()}</a>
				{/snippet}
			</ParaglideMessage>
		</p>
		<ol class="mt-4 grid max-w-2xl gap-4 text-sm">
			{#each steps as { title, about, isDone, isReady, action, to }, i (title)}
				<li class="flex items-start gap-3">
					<span
						class={[
							'grid size-6 shrink-0 place-content-center rounded-full border text-xs tabular-nums',
							i === next && 'border-primary text-primary-strong'
						]}
						aria-hidden="true"
					>
						{#if isDone}<CheckIcon class="size-4" />{:else}{i + 1}{/if}
					</span>
					<div class="flex flex-1 flex-wrap items-center justify-between gap-x-4 gap-y-2">
						<div class="min-w-48 flex-1">
							<p class={['leading-6', isDone ? 'text-muted-foreground' : 'font-medium']}>
								{title}
								{#if isDone}<span class="sr-only">{m.first_steps_done()}</span>{/if}
							</p>
							{#if !isDone}<p class="text-muted-foreground">{about}</p>{/if}
						</div>
						{#if isReady && !isDone}
							{const variant = $derived(i === next ? 'default' : 'outline')}
							{#if typeof to === 'object'}
								<div class="flex flex-wrap gap-2">
									<Button {variant} size="lg" href={href(to)}>{action}</Button>
									{#if to.name === 'add-device' && ledfx.devices.length === 0}<TryOnScreen />{/if}
								</div>
							{:else}
								<Button {variant} size="lg" onclick={to === 'new light' ? make : save}>
									{action}
								</Button>
							{/if}
						{/if}
					</div>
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

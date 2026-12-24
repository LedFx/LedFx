<!-- What an integration gives, and what it needs, for whoever is about to connect it. -->
<script lang="ts">
	import CheckIcon from '@lucide/svelte/icons/check';
	import ExternalLinkIcon from '@lucide/svelte/icons/external-link';
	import type { Guide } from '$lib/integration-guides';
	import CopyButton from './copy-button.svelte';
	import { m } from '$lib/paraglide/messages.js';

	let { guide }: { guide: Guide } = $props();
</script>

<div class="grid gap-6 text-sm">
	<section aria-labelledby="gives">
		<h2 id="gives" class="mb-3 text-base font-medium">{m.integration_guide_gives()}</h2>
		<ul class="grid gap-2">
			{#each guide.gives as text (text)}
				<li class="flex gap-2.5">
					<CheckIcon class="mt-0.5 size-4 shrink-0 text-online" aria-hidden="true" />{text()}
				</li>
			{/each}
		</ul>
	</section>
	<section aria-labelledby="needs">
		<h2 id="needs" class="mb-3 text-base font-medium">{m.integration_guide_needs()}</h2>
		<ol class="grid gap-4">
			{#each guide.needs as { title, text, link, command }, i (title)}
				<li class="flex gap-3">
					<span
						class="grid size-6 shrink-0 place-content-center rounded-full bg-secondary text-xs font-medium tabular-nums"
						aria-hidden="true"
					>
						{i + 1}
					</span>
					<div class="grid min-w-0 flex-1 gap-1">
						<h3 class="font-medium">{title()}</h3>
						<p class="text-muted-foreground">{text()}</p>
						{#if command}
							<div class="mt-1 flex items-center gap-2">
								<code translate="no" class="rounded-md border bg-card px-2 py-1">
									<!-- A line ends between words, not after a hyphen. -->
									{#each command.split(' ') as word, index (index)}
										{index > 0 ? ' ' : ''}<span class="whitespace-nowrap">{word}</span>
									{/each}
								</code>
								<CopyButton text={command} label={m.integration_guide_copy()} />
							</div>
						{/if}
						{#if link}
							<a
								href={link.url}
								target="_blank"
								rel="noreferrer"
								class="inline-flex w-fit items-center gap-1.5 text-link"
							>
								{link.label()}<ExternalLinkIcon class="size-3.5" aria-hidden="true" />
							</a>
						{/if}
					</div>
				</li>
			{/each}
		</ol>
	</section>
</div>

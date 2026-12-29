<!-- A long text of LedFx's or somebody else's, as it is, in a box that scrolls. -->
<script lang="ts">
	/** label: what it is, for whoever can't see where it stands. */
	let { label, text }: { label: string; text: string } = $props();

	/** A browser skips the blocks out of sight: a log of 4 MB as one would stop a phone for seconds. */
	const LINES = 200;
	const blocks = $derived.by(() => {
		const lines = text.split('\n');
		return Array.from({ length: Math.ceil(lines.length / LINES) }, (_, i) =>
			lines.slice(i * LINES, (i + 1) * LINES).join('\n')
		);
	});
</script>

<!-- It scrolls, so the keyboard has to reach it. They are written in English. -->
<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
<div
	role="region"
	aria-label={label}
	tabindex="0"
	lang="en"
	translate="no"
	class="h-80 overflow-y-auto rounded-md bg-muted p-3 text-xs wrap-anywhere whitespace-pre-wrap"
>
	{#each blocks as block, i (i)}
		<div class="[contain-intrinsic-block-size:auto_200lh] [content-visibility:auto]">{block}</div>
	{/each}
</div>

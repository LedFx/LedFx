<!-- How something is, in a word and a colour. -->
<script lang="ts">
	let { tone, text }: { tone: 'good' | 'bad' | 'neutral'; text: string } = $props();
	const COLORS = {
		good: 'text-online',
		bad: 'text-destructive',
		neutral: 'text-muted-foreground'
	};
</script>

<span class={['flex items-start gap-2 text-sm', COLORS[tone]]}>
	<span class="mt-1.5 size-2 shrink-0 rounded-full bg-current" aria-hidden="true"></span>
	{text}
</span>

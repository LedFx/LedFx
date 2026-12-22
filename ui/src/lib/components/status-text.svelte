<!-- How something is, in a word and a colour. -->
<script lang="ts">
	let { tone, text }: { tone: 'good' | 'bad' | 'neutral'; text: string } = $props();
	const COLORS = {
		good: 'text-online',
		bad: 'text-destructive',
		neutral: 'text-muted-foreground'
	};
</script>

<p class={['flex items-center gap-2 text-sm', COLORS[tone]]}>
	<span class="size-2 rounded-full bg-current" aria-hidden="true"></span>
	{text}
</p>

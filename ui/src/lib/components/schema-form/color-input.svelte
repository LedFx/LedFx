<!-- The browser's own colour picker, with its name beside it. -->
<script lang="ts">
	/** value: #rrggbb, the only form the picker takes. */
	let {
		label,
		value,
		onchange
	}: { label: string; value: string; onchange: (css: string) => void } = $props();
</script>

<label class="flex items-center justify-between gap-3 text-sm font-medium">
	{label}
	<input
		type="color"
		{value}
		class="h-9 w-24 cursor-pointer rounded-md"
		oninput={(event) => onchange(event.currentTarget.value)}
	/>
</label>

<!-- The browser's own colour picker, with its name beside it. -->
<script lang="ts">
	/** value: #rrggbb, the only form the picker takes. */
	let {
		label,
		value,
		bare = false,
		onchange
	}: {
		label: string;
		value: string;
		/** The name is only for a screen reader, and the picker fills the row. */
		bare?: boolean;
		onchange: (css: string) => void;
	} = $props();
</script>

<label
	class={['flex items-center justify-between gap-3 text-sm font-medium', bare && 'min-w-0 flex-1']}
>
	<span class={[bare && 'sr-only']}>{label}</span>
	<input
		type="color"
		{value}
		class={['cursor-pointer rounded-md', bare ? 'h-8 w-full' : 'h-9 w-24']}
		oninput={(event) => onchange(event.currentTarget.value)}
	/>
</label>

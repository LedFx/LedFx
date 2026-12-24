<!-- One of a list to choose from, which counts at once. -->
<script lang="ts">
	import { untrack, type Snippet } from 'svelte';

	interface Props {
		/** Of the whole list. */
		name: string;
		label: string;
		checked: boolean;
		disabled?: boolean;
		/** LedFx is at it. */
		busy?: boolean;
		choose: () => void;
		/** How it is with this one. */
		children?: Snippet;
	}
	let { name, label, checked, disabled = false, busy = false, choose, children }: Props = $props();

	/** In a long list, the one that is chosen when the page opens. */
	function showChosen(row: HTMLElement) {
		const list = row.closest('ul');
		if (!list || !untrack(() => checked)) return;
		const [at, all] = [row.getBoundingClientRect(), list.getBoundingClientRect()];
		if (at.bottom > all.bottom) list.scrollTop += at.top - all.top - (all.height - at.height) / 2;
	}
</script>

<label
	{@attach showChosen}
	aria-busy={busy}
	class="flex min-h-11 min-w-0 flex-1 cursor-pointer items-center gap-3 px-4 py-2 text-sm aria-busy:animate-pulse"
>
	<input
		type="radio"
		{name}
		class="size-4 shrink-0 accent-primary"
		{checked}
		{disabled}
		onchange={choose}
	/>
	<span class="min-w-0 flex-1 font-medium break-words">{label}</span>
	{@render children?.()}
</label>

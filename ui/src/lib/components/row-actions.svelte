<!-- Moves one of an ordered list, or takes it out. -->
<script lang="ts">
	import ArrowDownIcon from '@lucide/svelte/icons/arrow-down';
	import ArrowUpIcon from '@lucide/svelte/icons/arrow-up';
	import XIcon from '@lucide/svelte/icons/x';
	import { tick } from 'svelte';
	import { keepFocus } from '$lib/focus';
	import IconButton from './icon-button.svelte';

	interface Props {
		upLabel: string;
		downLabel: string;
		removeLabel: string;
		isFirst: boolean;
		isLast: boolean;
		/** -1 is up, 1 is down. */
		onmove: (by: -1 | 1) => void;
		onremove: () => void;
	}
	let { upLabel, downLabel, removeLabel, isFirst, isLast, onmove, onremove }: Props = $props();

	/** The focus goes to the same button of the next one, so that several can go one after another. */
	async function remove({ currentTarget }: MouseEvent) {
		const row = (currentTarget as Element).closest('li')!;
		const list = row.parentElement!;
		const index = [...list.children].indexOf(row);
		onremove();
		await tick();
		const next = list.children[index] ?? list.lastElementChild;
		next?.querySelector<HTMLElement>('[data-removes]')?.focus();
		await keepFocus();
	}
</script>

<IconButton
	class="text-muted-foreground"
	label={upLabel}
	icon={ArrowUpIcon}
	disabled={isFirst}
	onclick={() => onmove(-1)}
/>
<IconButton
	class="text-muted-foreground"
	label={downLabel}
	icon={ArrowDownIcon}
	disabled={isLast}
	onclick={() => onmove(1)}
/>
<IconButton
	data-removes
	class="text-muted-foreground"
	label={removeLabel}
	icon={XIcon}
	onclick={remove}
/>

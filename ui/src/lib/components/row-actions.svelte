<!-- Moves one of an ordered list, or takes it out. -->
<script lang="ts">
	import ArrowDownIcon from '@lucide/svelte/icons/arrow-down';
	import ArrowUpIcon from '@lucide/svelte/icons/arrow-up';
	import XIcon from '@lucide/svelte/icons/x';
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
<IconButton class="text-muted-foreground" label={removeLabel} icon={XIcon} onclick={onremove} />

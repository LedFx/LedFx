<script lang="ts">
	import SearchIcon from '@lucide/svelte/icons/search';
	import { Input } from '$lib/components/ui/input';

	interface Props {
		value: string;
		label: string;
		placeholder: string;
		class?: string;
	}
	let { value = $bindable(), label, placeholder, class: className }: Props = $props();
</script>

<div class={['relative', className]}>
	<SearchIcon
		class="pointer-events-none absolute top-2.5 left-3 size-4 text-muted-foreground"
		aria-hidden="true"
	/>
	<Input type="search" bind:value aria-label={label} {placeholder} class="h-9 pl-9" />
</div>

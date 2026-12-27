<script lang="ts">
	import { Popover as PopoverPrimitive } from "bits-ui";
	import { watchDialog } from "$lib/state/open-dialogs";

	let { open = $bindable(false), ...restProps }: PopoverPrimitive.RootProps = $props();

	// So that Back closes it.
	$effect(() => {
		if (open) return watchDialog(() => (open = false));
	});
</script>

<PopoverPrimitive.Root bind:open {...restProps} />

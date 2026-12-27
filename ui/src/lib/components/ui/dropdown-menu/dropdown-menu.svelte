<script lang="ts">
	import { DropdownMenu as DropdownMenuPrimitive } from "bits-ui";
	import { watchDialog } from "$lib/state/open-dialogs";

	let { open = $bindable(false), ...restProps }: DropdownMenuPrimitive.RootProps = $props();

	// So that Back closes it.
	$effect(() => {
		if (open) return watchDialog(() => (open = false));
	});
</script>

<DropdownMenuPrimitive.Root bind:open {...restProps} />

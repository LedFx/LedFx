<script lang="ts">
	import { Dialog as DialogPrimitive } from "bits-ui";
	import { watchDialog } from "$lib/state/open-dialogs";

	let { open = $bindable(false), ...restProps }: DialogPrimitive.RootProps = $props();

	// So that Back closes it.
	$effect(() => {
		if (open) return watchDialog(() => (open = false));
	});
</script>

<DialogPrimitive.Root bind:open {...restProps} />

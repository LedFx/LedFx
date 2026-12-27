<!-- Puts a text on the clipboard. label: "Copy …" in full, for whoever can't see what stands beside it. -->
<script lang="ts">
	import CopyIcon from '@lucide/svelte/icons/copy';
	import { copyAndTell } from '$lib/clipboard';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';

	let { text, label }: { text: string; label: string } = $props();
</script>

<Button variant="outline" size="sm" onclick={() => copyAndTell(text)} aria-label={label}>
	<CopyIcon />{m.action_copy()}
</Button>

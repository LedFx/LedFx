<!-- Puts a text on the clipboard. label: "Copy …" in full, for whoever can't see what stands beside it. -->
<script lang="ts">
	import CopyIcon from '@lucide/svelte/icons/copy';
	import { toast } from 'svelte-sonner';
	import { copyText } from '$lib/clipboard';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';

	let { text, label }: { text: string; label: string } = $props();

	async function copy() {
		if (await copyText(text)) toast.success(m.copy_button_done());
		else toast.error(m.copy_button_refused());
	}
</script>

<Button variant="outline" size="sm" onclick={copy} aria-label={label}>
	<CopyIcon />{m.action_copy()}
</Button>

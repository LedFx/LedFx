<!--
	What a setting does, behind a button: most of LedFx's descriptions repeat the label, and shown at
	once they took half of the form. A popover, not a tooltip, so that it works by touch too.
-->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import InfoIcon from '@lucide/svelte/icons/info';
	import * as Popover from '$lib/components/ui/popover';

	let { label, text }: { label: string; text: string } = $props();
</script>

<Popover.Root>
	<Popover.Trigger
		aria-label={m.help_tip_about({ label })}
		class="grid size-6 shrink-0 place-items-center rounded-md text-muted-foreground opacity-0 group-focus-within/field:opacity-100 group-hover/field:opacity-100 hover:text-foreground focus-visible:opacity-100 pointer-coarse:opacity-100 data-open:opacity-100"
	>
		<InfoIcon class="size-3.5" />
	</Popover.Trigger>
	<Popover.Content side="top" class="w-auto max-w-64 px-3 py-2 text-sm">{text}</Popover.Content>
</Popover.Root>

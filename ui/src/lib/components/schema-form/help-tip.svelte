<!--
	What a setting does, behind a button: shown at once, the texts took half of the form. The button is
	always in sight, or nobody would know that there is a text, but quiet: a form can have 25 of them.
	A popover, not a tooltip, so that it works by touch too.
-->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import InfoIcon from '@lucide/svelte/icons/info';
	import * as Popover from '$lib/components/ui/popover';

	let { label, text }: { label: string; text: string } = $props();
	const uid = $props.id();
	let open = $state(false);
</script>

<!-- The focus stays on the button, as there is nothing to do in the text. A screen reader has it from there. -->
<span id="{uid}-text" hidden>{text}</span>
<Popover.Root bind:open>
	<Popover.Trigger
		aria-label={m.help_tip_about({ label })}
		aria-describedby="{uid}-text"
		onblur={() => (open = false)}
		class="grid size-6 shrink-0 place-items-center rounded-md text-muted-foreground/70 hover:text-foreground focus-visible:text-foreground data-open:text-foreground"
	>
		<InfoIcon class="size-3.5" />
	</Popover.Trigger>
	<Popover.Content
		side="top"
		trapFocus={false}
		onOpenAutoFocus={(event) => event.preventDefault()}
		onCloseAutoFocus={(event) => event.preventDefault()}
		class="w-auto max-w-64 px-3 py-2 text-sm"
	>
		<span aria-hidden="true">{text}</span>
	</Popover.Content>
</Popover.Root>

<!-- A box with what LedFx can do: its name, a sentence and a switch, and below them the rest. -->
<script lang="ts">
	import type { Snippet } from 'svelte';
	import QuickSwitch from './quick-switch.svelte';

	interface Props {
		title: string;
		about: string | Snippet;
		isOn: boolean;
		turn: (on: boolean) => Promise<unknown>;
		children?: Snippet;
	}
	let { title, about, isOn, turn, children }: Props = $props();
	const uid = $props.id();
</script>

<section aria-labelledby="{uid}-title" class="panel">
	<div class="flex items-center justify-between gap-6 p-4 md:px-5">
		<div class="min-w-0">
			<h2 id="{uid}-title" class="text-base font-medium">{title}</h2>
			<p id="{uid}-about" class="text-sm text-muted-foreground">
				{#if typeof about === 'string'}{about}{:else}{@render about()}{/if}
			</p>
		</div>
		<QuickSwitch name={title} describedby="{uid}-about" {isOn} {turn} />
	</div>
	{@render children?.()}
</section>

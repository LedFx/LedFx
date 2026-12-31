<!--
	What a button says, and what it says while it does it. Each has its room, so that neither the button
	nor what stands beside it moves.
-->
<script lang="ts">
	interface Props {
		busy: boolean;
		text: string;
		meanwhile: string;
		/** What else the button says at other times. */
		others?: string[];
	}
	let { busy, text, meanwhile, others = [] }: Props = $props();
	const shown = $derived(busy ? meanwhile : text);
	const hidden = $derived(new Set([text, meanwhile, ...others].filter((each) => each !== shown)));
</script>

<span class="grid justify-items-center *:col-start-1 *:row-start-1">
	<span>{shown}</span>
	{#each hidden as each (each)}<span class="invisible" aria-hidden="true">{each}</span>{/each}
</span>

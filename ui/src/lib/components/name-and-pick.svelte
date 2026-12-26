<!-- Makes something new out of others: its name, and which ones are in it. -->
<script lang="ts" generics="Item extends { id: string; name: string }">
	import Checklist from './checklist.svelte';
	import NameDialog from './name-dialog.svelte';

	interface Props {
		open: boolean;
		title: string;
		description: string;
		/** Names that can't be used again. */
		taken: string[];
		legend: string;
		items: Item[];
		noteOn: (item: Item) => string;
		/** What it says while none is picked. */
		none: string;
		save: (name: string, picked: Item[]) => Promise<void>;
	}
	let {
		open = $bindable(),
		title,
		description,
		taken,
		legend,
		items,
		noteOn,
		none,
		save
	}: Props = $props();

	let picked = $state<Record<string, boolean>>({});
	const chosen = $derived(items.filter(({ id }) => picked[id]));
</script>

<NameDialog
	bind:open
	{title}
	{description}
	{taken}
	missing={chosen.length > 0 ? undefined : none}
	save={(name) => save(name, chosen)}
	onclosed={() => (picked = {})}
>
	<Checklist
		{legend}
		{items}
		isIn={({ id }) => picked[id] ?? false}
		onpick={({ id }, value) => (picked[id] = value)}
		{noteOn}
	/>
</NameDialog>

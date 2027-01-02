<!-- Several of a list to choose, by name. -->
<script lang="ts" generics="Item extends { id: string; name: string }">
	import { Checkbox } from '$lib/components/ui/checkbox';
	import { Label } from '$lib/components/ui/label';
	import { byName } from '$lib/text';

	interface Props {
		legend: string;
		items: Item[];
		isIn: (item: Item) => boolean;
		onpick: (item: Item, isIn: boolean) => void;
		/** What to know about it when choosing. */
		noteOn: (item: Item) => string;
	}
	let { legend, items, isIn, onpick, noteOn }: Props = $props();
</script>

<fieldset>
	<legend class="mb-1 text-sm font-medium">{legend}</legend>
	<div class="max-h-64 divide-y overflow-y-auto rounded-lg border">
		{#each items.toSorted(byName) as item (item.id)}
			<Label class="flex min-h-10 items-center gap-3 px-3 font-normal">
				<Checkbox bind:checked={() => isIn(item), (value) => onpick(item, value)} />
				<span class="min-w-0 flex-1 py-1 leading-snug wrap-anywhere">{item.name}</span>
				<!-- Two lines of it are no higher than the row. -->
				<span class="max-w-28 text-right text-balance text-muted-foreground">{noteOn(item)}</span>
			</Label>
		{/each}
	</div>
</fieldset>

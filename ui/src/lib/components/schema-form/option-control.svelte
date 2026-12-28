<!-- A choice among options. Their values can be numbers or "", so the select works with positions. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import * as Select from '$lib/components/ui/select';
	import type { ControlProps } from './control-props';
	import type { Option } from './sources';

	interface Props extends ControlProps {
		options: Option[];
		/** What "None" sends. Without it there is no "None". */
		empty?: null | '';
		/** When there is no value yet. */
		placeholder?: string;
	}
	let { options, value, empty, placeholder, disabled, onchange, ...trigger }: Props = $props();

	const all = $derived<Option[]>([
		...(empty === undefined ? [] : [{ value: empty, label: m.option_control_none() }]),
		...options
	]);
	const current = $derived(all.findIndex((option) => option.value === value));
</script>

<Select.Root
	type="single"
	{disabled}
	bind:value={
		() => String(current),
		(position) => {
			const chosen = all[Number(position)];
			if (chosen && chosen.value !== value) onchange(chosen.value);
		}
	}
>
	<Select.Trigger {...trigger} class="w-full">
		<span class="truncate">
			{all[current]?.label ??
				(value === undefined && placeholder ? placeholder : m.option_control_gone())}
		</span>
	</Select.Trigger>
	<Select.Content class="max-w-(--bits-select-content-available-width)">
		{#each all as option, position (position)}
			<Select.Item
				value={String(position)}
				label={option.label}
				class="*:[span]:last:shrink *:[span]:last:whitespace-normal"
			>
				<span>
					{option.label}
					{#if option.help}
						<span class="block text-muted-foreground">{option.help}</span>
					{/if}
				</span>
			</Select.Item>
		{/each}
	</Select.Content>
</Select.Root>

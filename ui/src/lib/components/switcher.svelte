<!-- One of a few to show. -->
<script lang="ts" generics="Key extends string">
	interface Props {
		value: Key;
		label: string;
		options: readonly { key: Key; label: string }[];
		class?: string;
	}
	let { value = $bindable(), label, options, class: className }: Props = $props();
</script>

<div
	class={['grid auto-cols-fr grid-flow-col gap-1 rounded-lg bg-muted p-1', className]}
	role="group"
	aria-label={label}
>
	{#each options as { key, label } (key)}
		<button
			type="button"
			aria-pressed={value === key}
			class="min-h-9 rounded-md px-3 text-sm font-medium whitespace-nowrap text-muted-foreground aria-pressed:bg-background aria-pressed:text-foreground aria-pressed:shadow-sm"
			onclick={() => (value = key)}
		>
			{label}
		</button>
	{/each}
</div>

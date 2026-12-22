<!-- A password. The stored one is never shown, and stays unless something is typed. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import XIcon from '@lucide/svelte/icons/x';
	import IconButton from '../icon-button.svelte';
	import { Input } from '$lib/components/ui/input';
	import type { ControlProps } from './control-props';

	interface Props extends ControlProps {
		label: string;
		/** LedFx has one. */
		isStored: boolean;
	}
	let { label, isStored, value, onchange, ...input }: Props = $props();

	/** Empty text takes the stored one away; without a value it stays. */
	const isRemoved = $derived(value === '');
</script>

<div class="flex items-center gap-2">
	<Input
		{...input}
		type="password"
		autocomplete="new-password"
		value={typeof value === 'string' ? value : ''}
		placeholder={isRemoved
			? m.secret_control_goes()
			: isStored
				? m.secret_control_stored()
				: undefined}
		onchange={({ currentTarget }) => onchange(currentTarget.value || undefined)}
	/>
	{#if isStored && !isRemoved}
		<IconButton
			class="text-muted-foreground"
			label={m.secret_control_remove({ label: label.toLowerCase() })}
			title={m.secret_control_remove_title()}
			icon={XIcon}
			onclick={() => onchange('')}
		/>
	{/if}
</div>

<!-- Turns something on or off at once: a Draft of one setting, whose refusal is a toast. -->
<script lang="ts">
	import { toast } from 'svelte-sonner';
	import { Switch } from '$lib/components/ui/switch';
	import { m } from '$lib/paraglide/messages.js';
	import { Draft } from '$lib/state/draft.svelte';

	interface Props {
		/** What it turns on. */
		name: string;
		/** What a message calls it, where the name is a sentence. */
		short?: string;
		isOn: boolean;
		turn: (on: boolean) => Promise<unknown>;
		/** The id of the text that says what it does. */
		describedby?: string;
		disabled?: boolean;
		title?: string;
		class?: string;
	}
	let { name, short = name, isOn, turn, describedby, disabled = false, ...rest }: Props = $props();

	const draft = new Draft(
		(changes) => turn(changes.on as boolean),
		(_, on, reason) =>
			toast.error(
				on ? m.quick_switch_stays_off({ name: short }) : m.quick_switch_stays_on({ name: short }),
				{
					description: reason
				}
			)
	);
</script>

<Switch
	{...rest}
	bind:checked={() => draft.over({ on: isOn }).on as boolean, (on) => draft.set('on', on)}
	{disabled}
	aria-label={name}
	aria-describedby={describedby}
/>

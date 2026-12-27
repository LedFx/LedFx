<!-- Asks for a light, such as the one that is to run an effect. -->
<script lang="ts">
	import type { VirtualId } from '$lib/api/types';
	import OptionControl from '$lib/components/schema-form/option-control.svelte';
	import { Label } from '$lib/components/ui/label';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { optionsByName } from '$lib/text';
	import ConfirmDialog from './confirm-dialog.svelte';

	interface Props {
		open: boolean;
		title: string;
		description: string;
		/** What the button says. */
		action: string;
		cancel?: string;
		/**
		 * The light whose page the person came from, a Blender's helper too. No other is ever chosen
		 * for them.
		 */
		light?: VirtualId;
		choose: (light: VirtualId) => Promise<void>;
	}
	let { open = $bindable(), title, description, action, cancel, light, choose }: Props = $props();
	const ledfx = useLedFx();
	const uid = $props.id();

	let chosen = $state<VirtualId>();
	const id = $derived(chosen ?? (light && ledfx.virtual(light)?.id));
	const options = $derived(
		optionsByName(ledfx.virtuals.filter((each) => !each.blender_helper || each.id === light))
	);
</script>

<ConfirmDialog
	bind:open
	{title}
	{description}
	{action}
	{cancel}
	variant="default"
	canConfirm={!!id}
	confirm={() => choose(id!)}
	onclosed={() => (chosen = undefined)}
>
	<div class="grid gap-2">
		<Label for="{uid}-light">{m.choose_light_label()}</Label>
		<OptionControl
			id="{uid}-light"
			{options}
			value={id}
			placeholder={m.choose_light_choose()}
			disabled={false}
			onchange={(value) => (chosen = value as VirtualId)}
		/>
	</div>
</ConfirmDialog>

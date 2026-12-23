<!-- Asks which light is to run an effect, and opens its page. -->
<script lang="ts">
	import type { VirtualId } from '$lib/api/types';
	import OptionControl from '$lib/components/schema-form/option-control.svelte';
	import { Label } from '$lib/components/ui/label';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { byName } from '$lib/text';
	import ConfirmDialog from './confirm-dialog.svelte';

	interface Props {
		open: boolean;
		/** The type of the effect. */
		effect: string;
		title: string;
		description: string;
		/** The light whose page the person came from. No other is ever chosen for them. */
		light?: VirtualId;
	}
	let { open = $bindable(), effect, title, description, light }: Props = $props();
	const ledfx = useLedFx();
	const uid = $props.id();

	let chosen = $state<VirtualId>();
	const id = $derived(chosen ?? (light && ledfx.virtual(light)?.id));
	const options = $derived(
		ledfx.virtuals.toSorted(byName).map(({ id, name }) => ({ value: id, label: name }))
	);

	async function run() {
		await ledfx.api.startEffect(id!, effect);
		goTo({ name: 'light', id: id! });
	}
</script>

<ConfirmDialog
	bind:open
	{title}
	{description}
	action={m.run_effect_action()}
	cancel={m.run_effect_not_now()}
	variant="default"
	canConfirm={!!id}
	confirm={run}
	onclosed={() => (chosen = undefined)}
>
	<div class="grid gap-2">
		<Label for="{uid}-light">{m.run_effect_light()}</Label>
		<OptionControl
			id="{uid}-light"
			{options}
			value={id}
			placeholder={m.run_effect_choose()}
			disabled={false}
			onchange={(value) => (chosen = value as VirtualId)}
		/>
	</div>
</ConfirmDialog>

<!-- Offers to make a light of its own for each part of this one. -->
<script lang="ts">
	import SplitIcon from '@lucide/svelte/icons/split';
	import { GAP, type Segment, type Virtual } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import * as Dialog from '$lib/components/ui/dialog';
	import { planOf } from '$lib/layout/split';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import SplitForm from './split-form.svelte';

	let { light }: { light: Virtual } = $props();
	const ledfx = useLedFx();
	let open = $state(false);

	const isGone = ({ device_id }: Segment) =>
		device_id !== GAP && !ledfx.device(device_id)?.isLoaded;
	const plan = $derived(planOf(light, isGone));
</script>

{#if plan}
	<Button variant="ghost" size="lg" class="text-muted-foreground" onclick={() => (open = true)}>
		<SplitIcon />{m.split_light_button()}
	</Button>
	<Dialog.Root bind:open>
		<Dialog.Content class="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-lg">
			<Dialog.Header>
				<Dialog.Title>{m.split_light_title({ name: light.name })}</Dialog.Title>
				<Dialog.Description>
					{#if 'reason' in plan}
						{plan.reason}
					{:else}
						{m.split_light_about()}
					{/if}
				</Dialog.Description>
			</Dialog.Header>
			{#if 'reason' in plan}
				<Dialog.Footer>
					<Button variant="outline" size="lg" onclick={() => (open = false)}>
						{m.action_close()}
					</Button>
				</Dialog.Footer>
			{:else}
				<SplitForm {light} {plan} onclose={() => (open = false)} />
			{/if}
		</Dialog.Content>
	</Dialog.Root>
{/if}

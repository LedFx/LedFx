<script lang="ts">
	import type { Integration } from '$lib/api/types';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import QuickSwitch from './quick-switch.svelte';

	let { integration, class: className }: { integration: Integration; class?: string } = $props();
	const ledfx = useLedFx();
</script>

<QuickSwitch
	name={integration.name}
	isOn={integration.active}
	turn={(on) => ledfx.api.setIntegrationActive(integration.id, on)}
	class={className}
/>

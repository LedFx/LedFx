<!-- Whether a lighting desk has a say in a light or a venue: shown only where one has. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import QuickSwitch from './quick-switch.svelte';

	interface Props {
		/** What it has a say in, for people who can't see the page. */
		of: string;
		isPaused: boolean;
		pause: (paused: boolean) => Promise<void>;
	}
	let { of, isPaused, pause }: Props = $props();
</script>

<div class="flex items-center gap-2 text-sm text-muted-foreground">
	<span aria-hidden="true">{m.desk_switch_label()}</span>
	<QuickSwitch
		name={m.desk_switch_name({ name: of })}
		short={m.desk_switch_label()}
		title={isPaused ? m.desk_switch_paused() : m.desk_switch_counts()}
		isOn={!isPaused}
		turn={(on) => pause(!on)}
	/>
</div>

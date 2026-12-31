<!--
	The one button about new versions. Once there is one, it opens the window that installs it or says how
	to get it. It keeps its place and its width, whatever it says.
-->
<script lang="ts">
	import { Button } from '$lib/components/ui/button';
	import { installsItself, newerOf } from '$lib/newer';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import BusyText from './busy-text.svelte';

	interface Props {
		open: boolean;
		/** Looks for a new version while LedFx knows of none. */
		check?: () => void;
		isChecking?: boolean;
	}
	let { open = $bindable(), check, isChecking = false }: Props = $props();
	const ledfx = useLedFx();
	const updates = $derived(ledfx.updates);
	const isNewer = $derived(!!newerOf(updates));

	const text = $derived.by(() => {
		if (!updates || !isNewer) return m.update_check_button();
		if (ledfx.install.isUnderWay) return m.update_button_progress();
		return installsItself(updates) ? m.update_now_button() : m.update_button_how();
	});
	/** LedFx still checks the new version. */
	const isTooSoon = $derived(
		!!updates &&
			isNewer &&
			installsItself(updates) &&
			!updates.can_install &&
			!ledfx.install.isUnderWay
	);
</script>

<Button
	size="lg"
	variant={isNewer ? 'default' : 'outline'}
	disabled={isChecking || isTooSoon}
	onclick={() => (isNewer ? (open = true) : check?.())}
>
	<BusyText
		busy={isChecking}
		{text}
		meanwhile={m.update_check_looking()}
		others={[
			m.update_check_button(),
			m.update_now_button(),
			m.update_button_progress(),
			m.update_button_how()
		]}
	/>
</Button>

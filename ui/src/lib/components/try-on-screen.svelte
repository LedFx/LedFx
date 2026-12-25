<!-- Shows what LedFx does before there are any LEDs. -->
<script lang="ts">
	import { Button, type ButtonProps } from '$lib/components/ui/button';
	import { hasInput } from '$lib/first-steps';
	import { addOnScreen } from '$lib/on-screen';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo, router } from '$lib/router.svelte';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';

	let { variant = 'outline' }: Pick<ButtonProps, 'variant'> = $props();
	const ledfx = useLedFx();

	let busy = $state(false);
	async function show() {
		const from = router.current;
		busy = true;
		await attempt(m.on_screen_failed(), async () => {
			const id = await addOnScreen(ledfx, hasInput(ledfx));
			goTo({ name: 'light', id }, { from });
		});
		busy = false;
	}
</script>

<Button {variant} size="lg" disabled={busy} onclick={show}>{m.on_screen_try()}</Button>

<!-- Flashes all lights in white while it is held. A tap is a short flash. -->
<script lang="ts">
	import ZapIcon from '@lucide/svelte/icons/zap';
	import { onDestroy } from 'svelte';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { attempt } from '$lib/state/attempt';
	import { flashUntil } from '$lib/state/flash';
	import { useLedFx } from '$lib/state/ledfx.svelte';

	const ledfx = useLedFx();

	let finger = $state.raw<AbortController>();
	function hold() {
		if (finger) return; // a key that is held repeats, and a second finger changes nothing
		const { signal } = (finger = new AbortController());
		void attempt(m.flash_button_failed(), () => flashUntil(signal, ledfx.api)).then(() => {
			if (finger?.signal === signal) finger = undefined;
		});
	}
	function release() {
		finger?.abort();
		finger = undefined;
	}
	onDestroy(release);

	const isKey = ({ key }: KeyboardEvent) => key === ' ' || key === 'Enter';
	function press(event: KeyboardEvent) {
		if (!isKey(event)) return;
		event.preventDefault(); // else a click follows
		hold();
	}
	/** What a screen reader sends has no down and up, and no count of clicks. */
	function click({ detail }: MouseEvent) {
		if (detail > 0) return;
		hold();
		release();
	}
</script>

<svelte:window onblur={release} />

<Button
	class="h-16 flex-1 touch-none text-base select-none"
	disabled={ledfx.lightsOff}
	title={m.flash_button_about()}
	onpointerdown={(event) => {
		if (event.button !== 0) return;
		event.currentTarget.setPointerCapture(event.pointerId);
		hold();
	}}
	onpointerup={release}
	onpointercancel={release}
	onlostpointercapture={release}
	oncontextmenu={(event) => event.preventDefault()}
	onkeydown={press}
	onkeyup={(event) => isKey(event) && release()}
	onblur={release}
	onclick={click}
>
	<ZapIcon />{m.flash_button()}
</Button>

<!--
	Something that comes and goes by itself above what can be pressed. It moves none of that: what is there
	when the page opens is in its place, and what comes later is a message over the page, or waits for the
	next visit. What goes leaves its room, unless it went by a press in it.
-->
<script lang="ts">
	import { onDestroy, untrack, type Snippet } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { focusTitle } from '$lib/focus';
	import { m } from '$lib/paraglide/messages.js';

	interface Props {
		/** There is something to say now. */
		when: boolean;
		/** What the message says when it comes later. Without it, it waits for the next visit. */
		says?: string;
		/** Something is wrong. */
		isBad?: boolean;
		/** The message stays until somebody closes it, as one about something wrong does. */
		stays?: boolean;
		/** What the message's button does. If nothing else, it shows this in its place. */
		action?: { label: string; onClick: () => void };
		children?: Snippet;
	}
	let { when, says, isBad = false, stays = false, action, children }: Props = $props();
	const uid = $props.id();

	/** It has its place: it was there when the page opened, or somebody asked for it. */
	let isIn = $state(untrack(() => when && !!children));
	/** As high as it was, so that nothing comes up when it shrinks or goes. */
	let room = $state(0);
	let pressedAt = -Infinity;
	/** What goes this soon after a press in it went for that. */
	const SOON_MS = 2000;
	const wasPressed = () => performance.now() - pressedAt < SOON_MS;

	/** For a press that brings it: then it may come above the rest. */
	export function show() {
		isIn = true;
	}

	$effect.pre(() => {
		if (!when && wasPressed()) isIn = false;
	});

	const message = $derived(when && !isIn ? says : undefined);
	$effect(() => {
		if (!message) return void toast.dismiss(uid);
		untrack(() =>
			(isBad ? toast.error : toast)(message, {
				id: uid,
				duration: isBad || stays ? Infinity : 10_000,
				closeButton: true,
				action: action ?? {
					label: m.action_show(),
					onClick: () => {
						show();
						void focusTitle();
					}
				}
			})
		);
	});
	// Not at once: while a component goes, the list of messages reads as it was before.
	onDestroy(() => queueMicrotask(() => toast.dismiss(uid)));
</script>

<!-- On its side a phone needs less room for the same. -->
<svelte:window onresize={() => (room = 0)} />
{#if isIn}
	<div
		class="flow-root"
		style:min-height="{room}px"
		onclickcapture={() => (pressedAt = performance.now())}
	>
		{#if when}
			<div
				class="flow-root"
				bind:offsetHeight={
					null, (height: number) => (room = wasPressed() ? height : Math.max(room, height))
				}
			>
				{@render children?.()}
			</div>
		{/if}
	</div>
{/if}

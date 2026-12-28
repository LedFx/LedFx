<!--
	Something that comes and goes by itself above what can be pressed. It moves none of that: what is there
	when the page opens is in its place, and what comes later is a message over the page, or waits for the
	next visit. What goes leaves its room, unless it went by a press in it.
-->
<script lang="ts">
	import { onDestroy, untrack, type Snippet } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { focusTitle, keepFocus } from '$lib/focus';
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
		/** Somebody closed the message. */
		onclose?: () => void;
		children?: Snippet;
	}
	let { when, says, isBad = false, stays = false, action, onclose, children }: Props = $props();
	const uid = $props.id();

	/** It has its place: it was there when the page opened, or somebody asked for it. */
	let isIn = $state(untrack(() => when && !!children));
	let box = $state<HTMLElement>();
	/** As high as it was, so that nothing comes up when it shrinks or goes. */
	let room = $state(0);
	const measure = () => (room = when ? (box?.offsetHeight ?? 0) : 0);
	let width = innerWidth;
	let pressedAt = -Infinity;
	/** What goes this soon after a press in it went for that. */
	const SOON_MS = 2000;
	const wasPressed = () => performance.now() - pressedAt < SOON_MS;

	/** For a press that brings it: then it may come above the rest. */
	export function show() {
		isIn = true;
	}
	/** For what stays when the page changes: the next one opens with it, or without. */
	export function settle() {
		isIn = when && !!children;
		measure();
	}

	$effect.pre(() => {
		if (!when && wasPressed()) isIn = false;
	});

	/** What had the focus before a message took it, such as a field that somebody types in. */
	let before: HTMLElement | undefined;
	function remember({ target, relatedTarget }: FocusEvent) {
		const isInMessage = (each: EventTarget | null) =>
			each instanceof Element && !!each.closest('[data-sonner-toaster]');
		if (!isInMessage(target)) before = undefined;
		else if (!isInMessage(relatedTarget))
			before = relatedTarget instanceof HTMLElement ? relatedTarget : undefined;
	}

	const message = $derived(when && !isIn ? says : undefined);
	/** The button that was pressed goes with the message. What it opened may have the focus already. */
	function leave(options?: FocusOptions) {
		(document.activeElement as HTMLElement | null)?.blur();
		void keepFocus(() => focusTitle(options));
	}
	function tell(text: string) {
		(isBad ? toast.error : toast)(text, {
			id: uid,
			duration: isBad || stays ? Infinity : 10_000,
			closeButton: true,
			action: {
				label: action?.label ?? m.action_show(),
				onClick: () => {
					// It can still be pressed while it fades away.
					if (message && action) action.onClick();
					else if (message) show();
					leave({ preventScroll: !!action });
				}
			},
			onDismiss: () => {
				if (isGone || !message) return; // it went by itself
				if (before?.isConnected) before.focus({ preventScroll: true });
				else leave({ preventScroll: true });
				onclose?.();
			}
		});
	}
	$effect(() => {
		if (message) untrack(() => tell(message));
		else toast.dismiss(uid);
	});
	// Not at once: while a component goes, the list of messages reads as it was before.
	let isGone = false;
	onDestroy(() => {
		isGone = true;
		queueMicrotask(() => toast.dismiss(uid));
	});
</script>

<!-- On its side a phone needs less room for the same. Its keyboard and address bar change only the height. -->
<svelte:document onfocusin={remember} />
<svelte:window
	onresize={() => {
		if (width !== innerWidth) measure();
		width = innerWidth;
	}}
/>
{#if isIn}
	<div
		class="flow-root"
		style:min-height="{room}px"
		onclickcapture={() => (pressedAt = performance.now())}
	>
		{#if when}
			<div
				bind:this={box}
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

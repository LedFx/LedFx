<!-- Something to know or to do, above what is on a page. -->
<script lang="ts">
	import XIcon from '@lucide/svelte/icons/x';
	import type { Snippet } from 'svelte';
	import type { HTMLAttributes } from 'svelte/elements';
	import { focusTitle } from '$lib/focus';
	import { m } from '$lib/paraglide/messages.js';
	import IconButton from './icon-button.svelte';

	interface Props extends HTMLAttributes<HTMLElement> {
		/** It has a button that closes it. The label says what that closes. */
		close?: { label: string; run: () => void };
		children: Snippet;
	}
	let { close, class: className, children, ...rest }: Props = $props();
</script>

<svelte:element
	this={rest['aria-labelledby'] ? 'section' : 'div'}
	{...rest}
	class={['mb-6 panel p-4 text-sm md:px-5', close && 'relative pr-14 md:pr-14', className]}
>
	{@render children()}
	{#if close}
		<IconButton
			label={close.label}
			title={m.action_close()}
			icon={XIcon}
			class="absolute top-2 right-2 text-muted-foreground"
			onclick={() => {
				close.run();
				void focusTitle();
			}}
		/>
	{/if}
</svelte:element>

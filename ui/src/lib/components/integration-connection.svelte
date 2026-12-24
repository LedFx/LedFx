<!--
	How it is going with a connection that isn't there: what LedFx says is wrong, and what to look at.
-->
<script lang="ts">
	import LoaderIcon from '@lucide/svelte/icons/loader-circle';
	import type { Integration } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import TroubleText from './trouble-text.svelte';

	let { integration, checks = [] }: { integration: Integration; checks?: string[] } = $props();

	/** What LedFx says of these is all there is to know. The others can have many causes. */
	const CLEAR = ['wrong_login', 'too_old', 'unsupported', 'in_use', 'settings'];
	const trouble = $derived(integration.trouble);
	const hasFailed = $derived(trouble !== undefined || integration.state === 'failed');
	/** One that others connect to has none. */
	const address = $derived(integration.config.ip_address);
	const isWaiting = $derived(integration.state === 'connecting');
</script>

{#if isWaiting && !hasFailed}
	<p role="status" class="mb-6 flex max-w-3xl items-center gap-3 panel p-4 text-sm md:px-5">
		<LoaderIcon class="size-4 shrink-0 animate-spin text-muted-foreground" aria-hidden="true" />
		{address
			? m.integration_connection_connecting({ address })
			: m.integration_connection_starting()}
	</p>
{:else if hasFailed}
	<section
		role="status"
		aria-labelledby="no-connection"
		class="mb-6 grid max-w-3xl gap-2 rounded-xl border border-destructive/40 bg-card p-4 text-sm md:px-5"
	>
		<h2 id="no-connection" class="font-medium">
			{#if address}
				{m.integration_connection_none({ address })}
			{:else}
				{isWaiting ? m.integration_connection_not_yet() : m.integration_connection_cant_start()}
			{/if}
		</h2>
		{#if trouble}
			<p><TroubleText {trouble} /></p>
		{/if}
		{#if !CLEAR.includes(trouble?.code ?? '')}
			<ul class="grid list-disc gap-1 pl-5 text-muted-foreground">
				{#each checks as check (check)}<li>{check}</li>{/each}
			</ul>
		{/if}
		<p class="text-muted-foreground">
			{isWaiting ? m.integration_connection_trying() : m.integration_connection_stopped()}
		</p>
	</section>
{/if}

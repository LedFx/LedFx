<!-- LedFx updates itself: a press, how far it is, and why it didn't go. -->
<script lang="ts">
	import type { InstallStep } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import * as Dialog from '$lib/components/ui/dialog';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import ErrorText from './error-text.svelte';

	/** later: closes what this is in. */
	let { later }: { later: () => void } = $props();
	const ledfx = useLedFx();
	const install = $derived(ledfx.install);
	const updates = $derived(ledfx.updates!);

	const STEPS: Record<InstallStep['doing'], string> = {
		downloading: m.update_now_downloading(),
		checking: m.update_now_checking(),
		installing: m.update_now_installing()
	};
	const isAway = $derived(install.isHandedOver || (install.mayBeAway && ledfx.status !== 'ready'));
	const percent = $derived(install.step?.percent ?? undefined);
</script>

<!-- Only the step is read out, not each percent. -->
<p role="status">
	{#if isAway}
		{m.update_now_away()}
	{:else if install.step && ledfx.isLost}
		{m.shared_connection_lost()}
	{:else if install.step}
		{STEPS[install.step.doing]}
	{:else}
		{updates.cannot_install_reason ?? m.update_now_about()}
	{/if}
</p>
{#if install.step && !isAway && !ledfx.isLost}
	<div class="flex items-center gap-3">
		<div
			role="progressbar"
			aria-label={STEPS[install.step.doing]}
			aria-valuenow={percent}
			class="h-1.5 min-w-0 flex-1 overflow-hidden rounded-full bg-muted"
		>
			<!-- Without a number it only shows that something goes on. -->
			<div
				class={['h-full bg-primary', percent === undefined && 'motion-safe:animate-pulse']}
				style:width="{percent ?? 100}%"
			></div>
		</div>
		{#if percent !== undefined}
			<span class="w-10 text-right tabular-nums">{m.shared_percent({ number: percent })}</span>
		{/if}
	</div>
{/if}
{#if !install.isUnderWay}<ErrorText message={install.problem ?? ledfx.failedInstall} />{/if}
{#if !isAway}
	<Dialog.Footer>
		{#if install.step}
			{#if install.canCancel && !ledfx.isLost}
				<Button variant="outline" size="lg" onclick={() => install.cancel()}>
					{m.action_cancel()}
				</Button>
			{/if}
		{:else}
			<Button variant="outline" size="lg" onclick={later}>{m.update_now_later()}</Button>
			<Button size="lg" disabled={!updates.can_install} onclick={() => install.start()}>
				{m.update_now_button()}
			</Button>
		{/if}
	</Dialog.Footer>
{/if}

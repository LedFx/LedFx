<!-- What is new in a newer LedFx, and how to get it where this one was installed. -->
<script lang="ts">
	import type { Updates } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import * as Dialog from '$lib/components/ui/dialog';
	import { docsUrl } from '$lib/docs';
	import { canTryAgain, installsItself, newerOf, pageOf } from '$lib/newer';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { Submission } from '$lib/state/submission.svelte';
	import BusyText from './busy-text.svelte';
	import CopyButton from './copy-button.svelte';
	import ErrorText from './error-text.svelte';
	import OutsideLink from './outside-link.svelte';
	import UpdateNow from './update-now.svelte';

	let { open = $bindable() }: { open: boolean } = $props();
	const ledfx = useLedFx();
	const updates = $derived(ledfx.updates);
	const release = $derived(newerOf(updates));
	const page = $derived(release && pageOf(release));
	// It would open again by itself with the next one, an hour later maybe.
	$effect(() => {
		if (!release) open = false;
	});

	const request = new Submission();
	const tryAgain = () =>
		request.run(async () => {
			ledfx.updates = await ledfx.api.checkForUpdate();
		});

	/** As docs/installing.md has it. */
	const HOW: Partial<
		Record<
			Updates['installation'],
			{ text: () => string; commands?: string; to?: 'page' | 'guide' }
		>
	> = {
		windows_setup: { text: m.update_dialog_download, to: 'page' },
		windows_zip: { text: m.update_dialog_download, to: 'page' },
		mac_app: { text: m.update_dialog_download, to: 'page' },
		docker: {
			text: m.update_dialog_docker,
			commands: 'docker compose pull\ndocker compose up -d'
		},
		uv_tool: { text: m.update_dialog_uv, commands: 'uv tool upgrade ledfx' },
		python_package: { text: m.update_dialog_python, to: 'guide' },
		home_assistant: { text: m.update_dialog_home_assistant }
	};
	const isByItself = $derived(ledfx.install.isUnderWay || (!!updates && installsItself(updates)));
	const how = $derived(isByItself ? undefined : updates && HOW[updates.installation]);
</script>

{#if updates && release}
	<Dialog.Root bind:open onOpenChangeComplete={() => request.clear()}>
		<Dialog.Content class="max-h-[85dvh] overflow-y-auto sm:max-w-lg">
			<Dialog.Header>
				<Dialog.Title>
					{isByItself && !ledfx.install.isUnderWay
						? m.update_dialog_ask({ version: release.version })
						: m.shared_ledfx_version({ version: release.version })}
				</Dialog.Title>
				<Dialog.Description>
					{m.shared_update_have({ version: updates.current_version })}
				</Dialog.Description>
			</Dialog.Header>
			{#if release.notes}
				<!-- It scrolls, so the keyboard has to reach it. They are written in English. -->
				<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
				<div
					role="region"
					aria-label={m.shared_whats_new()}
					tabindex="0"
					lang="en"
					translate="no"
					class="max-h-[40dvh] min-w-0 overflow-y-auto rounded-md bg-muted p-3 break-words whitespace-pre-line"
				>
					{release.notes}
				</div>
			{/if}
			{#if page}<p><OutsideLink href={page}>{m.update_dialog_all()}</OutsideLink></p>{/if}
			{#if isByItself}
				<UpdateNow later={() => (open = false)} />
			{:else}
				<div class="grid gap-3 border-t pt-4">
					<p>{updates.cannot_install_reason} {how?.text()}</p>
					{#if how?.commands}
						<div class="flex items-start gap-3">
							<pre
								translate="no"
								class="min-w-0 flex-1 overflow-x-auto rounded-md bg-muted p-3 text-xs">{how.commands}</pre>
							<CopyButton label={m.update_dialog_copy()} text={how.commands} />
						</div>
					{:else if how?.to === 'guide'}
						<p>
							<OutsideLink href={docsUrl(ledfx.system, 'installing.html')}>
								{m.update_dialog_guide()}
							</OutsideLink>
						</p>
					{/if}
				</div>
			{/if}
			{#if page && how?.to === 'page'}
				<ErrorText message={request.problem} over={request.over} />
				<Dialog.Footer>
					{#if canTryAgain(updates)}
						<Button variant="outline" size="lg" disabled={request.busy} onclick={tryAgain}>
							<BusyText
								busy={request.busy}
								text={m.action_try_again()}
								meanwhile={m.update_check_looking()}
							/>
						</Button>
					{/if}
					<Button size="lg" href={page} target="_blank" rel="noreferrer">
						{m.update_dialog_get()}
					</Button>
				</Dialog.Footer>
			{/if}
		</Dialog.Content>
	</Dialog.Root>
{/if}

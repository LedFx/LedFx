<!-- What does what: each can be turned on or off, changed and removed. -->
<script lang="ts" generics="Link extends { id: string }">
	import type { Snippet } from 'svelte';
	import PencilIcon from '@lucide/svelte/icons/pencil';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import XIcon from '@lucide/svelte/icons/x';
	import { Button } from '$lib/components/ui/button';
	import { Skeleton } from '$lib/components/ui/skeleton';
	import { keepFocus } from '$lib/focus';
	import { m } from '$lib/paraglide/messages.js';
	import { attempt } from '$lib/state/attempt';
	import IconButton from './icon-button.svelte';
	import QuickSwitch from './quick-switch.svelte';

	interface Props {
		/** Not there until LedFx has told them. */
		links: Link[] | undefined;
		/** LedFx couldn't say what there is, which is then said above. */
		failed?: boolean;
		/** Where they are turned on and off, one that is neither can only be removed. */
		about: (link: Link) => { label: string; summary: string; isOn?: boolean };
		/** When there are none. */
		empty: string;
		/** What the button says that makes a new one. */
		add?: string;
		/** Why none can be added now. */
		cantAdd?: string | Snippet;
		/** Why none can be added or changed now. */
		blocked?: string;
		/** Without it they are always on. */
		turn?: (link: Link, on: boolean) => Promise<void>;
		/** Without one: a new one. */
		edit: (link?: Link) => void;
		remove: (link: Link) => Promise<void>;
	}
	let {
		links,
		failed = false,
		about,
		empty,
		add = m.action_add(),
		blocked,
		cantAdd = blocked,
		turn,
		edit,
		remove
	}: Props = $props();
</script>

<ul class="divide-y">
	{#if links}
		{#each links as link (link.id)}
			{@render row(link, about(link))}
		{:else}
			{#if !failed}
				<li class="p-4 text-sm text-muted-foreground md:px-5">{empty}</li>
			{/if}
		{/each}
	{:else if !failed}
		<li class="p-4 md:px-5">
			<Skeleton class="h-10" />
			<span class="sr-only">{m.shared_loading()}</span>
		</li>
	{/if}
</ul>
<div class="flex flex-wrap items-center justify-end gap-x-4 gap-y-2 border-t p-4 md:px-5">
	{#if cantAdd}
		<p class="flex-1 text-sm text-muted-foreground">
			{#if typeof cantAdd === 'string'}{cantAdd}{:else}{@render cantAdd()}{/if}
		</p>
	{/if}
	<Button variant="outline" disabled={cantAdd !== undefined} onclick={() => edit()}>
		<PlusIcon />{add}
	</Button>
</div>

{#snippet row(link: Link, { label, summary, isOn }: ReturnType<typeof about>)}
	<li class="flex items-center gap-1 py-3 pr-2 pl-4 md:pl-5">
		<div class="mr-2 min-w-0 flex-1">
			<h3 class="truncate text-sm font-medium">{label}</h3>
			<p
				class={['text-sm text-muted-foreground', isOn !== undefined && 'truncate']}
				title={summary}
			>
				{summary}
			</p>
		</div>
		{#if turn && isOn !== undefined}
			<QuickSwitch name={label} {isOn} turn={(on) => turn(link, on)} class="mr-2" />
		{/if}
		{#if !turn || isOn !== undefined}
			<IconButton
				class="text-muted-foreground"
				label={m.link_list_change({ name: label })}
				title={m.action_change()}
				icon={PencilIcon}
				disabled={blocked !== undefined}
				onclick={() => edit(link)}
			/>
		{/if}
		<IconButton
			class="text-muted-foreground"
			label={m.link_list_remove({ name: label })}
			title={m.action_remove()}
			icon={XIcon}
			onclick={async () => {
				await attempt(m.link_list_remove_failed(), () => remove(link));
				await keepFocus();
			}}
		/>
	</li>
{/snippet}

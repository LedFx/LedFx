<!-- What does what: each can be turned on or off, changed and removed. -->
<script lang="ts" generics="Link extends { id: string }">
	import type { Snippet } from 'svelte';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import { Button } from '$lib/components/ui/button';
	import { Skeleton } from '$lib/components/ui/skeleton';
	import { m } from '$lib/paraglide/messages.js';
	import MoreMenu from './more-menu.svelte';
	import QuickSwitch from './quick-switch.svelte';
	import RemoveDialog from './remove-dialog.svelte';

	interface Props {
		/** Not there until LedFx has told them. */
		links: Link[] | undefined;
		/** LedFx couldn't say what there is, which is then said above. */
		failed?: boolean;
		/** Where they are turned on and off, one that is neither can only be removed. */
		about: (link: Link) => {
			label: string;
			summary: string;
			/** The summary is in no language, as an address, so no browser translates it. */
			isLiteral?: boolean;
			isOn?: boolean;
		};
		/** When there are none. */
		empty: string;
		/** What the button says that makes a new one. */
		add?: string;
		/** Why none can be added now. */
		cantAdd?: string | Snippet;
		/** Why none can be added or changed now. */
		blocked?: string;
		/** Shows beside the button that makes a new one. */
		beside?: Snippet;
		/** Without it they are always on. */
		turn?: (link: Link, on: boolean) => Promise<void>;
		/** Without one: a new one. */
		edit: (link?: Link) => void;
		remove: (link: Link) => Promise<void>;
		/** What no longer happens once one is removed. */
		removeAbout: string;
	}
	let {
		links,
		failed = false,
		about,
		empty,
		add = m.action_add(),
		blocked,
		cantAdd = blocked,
		beside,
		turn,
		edit,
		remove,
		removeAbout
	}: Props = $props();

	let removing = $state(false);
	/** The one that is asked about, with what it is called. */
	let asked = $state.raw<{ link: Link; name: string }>();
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
<!-- The button stays at its top: what is beside it can take another line. -->
<div class="flex flex-wrap items-start justify-end gap-x-4 gap-y-2 border-t p-4 md:px-5">
	{#if cantAdd}
		<p class="flex-1 py-1.5 text-sm text-muted-foreground">
			{#if typeof cantAdd === 'string'}{cantAdd}{:else}{@render cantAdd()}{/if}
		</p>
	{:else if beside}
		<div class="min-w-0 flex-1 self-center">{@render beside()}</div>
	{/if}
	<Button variant="outline" disabled={cantAdd !== undefined} onclick={() => edit()}>
		<PlusIcon />{add}
	</Button>
</div>

{#snippet row(link: Link, { label, summary, isLiteral, isOn }: ReturnType<typeof about>)}
	<li class="flex items-center gap-1 py-3 pr-2 pl-4 md:pl-5">
		<div class="mr-2 min-w-0 flex-1">
			<h3 class="truncate text-sm font-medium">{label}</h3>
			<p
				class={['text-sm text-muted-foreground', isOn !== undefined && 'truncate']}
				title={summary}
				translate={isLiteral ? 'no' : undefined}
			>
				{summary}
			</p>
		</div>
		{#if turn && isOn !== undefined}
			<QuickSwitch name={label} {isOn} turn={(on) => turn(link, on)} class="mr-2" />
		{/if}
		<MoreMenu
			name={label}
			change={!turn || isOn !== undefined ? () => edit(link) : undefined}
			cantChange={blocked !== undefined}
			remove={() => {
				asked = { link, name: label };
				removing = true;
			}}
		/>
	</li>
{/snippet}

<RemoveDialog
	bind:open={removing}
	name={asked?.name ?? ''}
	description={removeAbout}
	remove={() => remove(asked!.link)}
/>

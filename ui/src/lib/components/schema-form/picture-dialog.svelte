<!-- The pictures that LedFx has, to choose from, to add to, and to remove your own. -->
<script lang="ts">
	import { tick } from 'svelte';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import Trash2Icon from '@lucide/svelte/icons/trash-2';
	import UploadIcon from '@lucide/svelte/icons/upload';
	import { messageOf } from '$lib/api/errors';
	import type { AcceptedPictures, Picture, Use } from '$lib/api/types';
	import { namesakeOf } from '$lib/api/v2/pictures';
	import { Button } from '$lib/components/ui/button';
	import * as Dialog from '$lib/components/ui/dialog';
	import { keepFocus } from '$lib/focus';
	import type { PictureList } from '$lib/state/picture-list.svelte';
	import { preferences } from '$lib/state/preferences.svelte';
	import { Submission } from '$lib/state/submission.svelte';
	import { isFound } from '$lib/text';
	import ConfirmDialog from '../confirm-dialog.svelte';
	import RemoveDialog from '../remove-dialog.svelte';
	import ErrorText from '../error-text.svelte';
	import NoMatch from '../no-match.svelte';
	import PictureTile from '../picture-tile.svelte';
	import SearchField from '../search-field.svelte';
	import UseList from '../use-list.svelte';
	import Thumbnail from './thumbnail.svelte';

	interface Props {
		open: boolean;
		path: string;
		list: PictureList;
		/** It can also be none, which the empty path stands for. */
		canBeNone?: boolean;
		/** What shows then. */
		none?: string;
		about?: string;
		onchange: (path: string) => void;
	}
	let {
		open = $bindable(),
		path,
		list,
		canBeNone = true,
		none = m.shared_effects_own(),
		about = m.picture_dialog_about(),
		onchange
	}: Props = $props();
	const pictures = $derived(list.all ?? []);
	const read = () => list.read();
	const ledfx = useLedFx();

	const submission = new Submission();
	let accepted = $state.raw<AcceptedPictures>();
	$effect(() => {
		if (!open) return;
		search = '';
		void submission
			.run(async () => {
				[accepted] = await Promise.all([ledfx.api.acceptedPictures(), read()]);
			})
			.then(tick)
			.then(() => tileOfChosen()?.scrollIntoView({ block: 'nearest' }));
	});

	let content = $state<HTMLElement | null>(null);
	let adder = $state<HTMLElement | null>(null);
	const tileOfChosen = () => content?.querySelector<HTMLElement>('[aria-pressed="true"]');
	/** The button that was pressed is gone, or was off for a while. */
	const goOn = () => (tileOfChosen() ?? adder)?.focus();

	const chosen = $derived(pictures.find((each) => each.path === path));
	let search = $state('');
	let field = $state<SearchField>();
	function showAll() {
		search = '';
		field?.focus();
		// With only a few pictures the search goes with what was typed.
		void keepFocus(goOn);
	}
	const found = $derived(pictures.filter(({ name }) => isFound(search, name)));
	const groups = $derived(
		[
			{ title: m.picture_dialog_yours(), items: found.filter(({ isMine }) => isMine) },
			{ title: m.picture_dialog_ledfx(), items: found.filter(({ isMine }) => !isMine) }
		].filter(({ items }) => items.length > 0)
	);

	/** With more than these one looks for a name, not for a picture. */
	const MANY = 24;
	let picker = $state<HTMLInputElement>();
	/** One whose name is taken: it waits for what to do with it. */
	let clash = $state.raw<{ file: File; with: Picture }>();
	let asking = $state(false);
	async function choose(file: File) {
		if (accepted && file.size > accepted.bytes) {
			const { megabytes } = accepted;
			submission.problem = m.picture_dialog_too_large({ name: file.name, megabytes });
			return;
		}
		const namesake = namesakeOf(file, pictures);
		if (namesake) {
			clash = { file, with: namesake };
			asking = true;
			return;
		}
		const isAdded = await submission.run(() => add(file));
		await tick();
		if (isAdded) goOn();
		else adder?.focus();
	}
	async function add(file: File) {
		const added = await ledfx.api.addPicture(file);
		await read();
		search = ''; // which could hide it
		onchange(added);
	}
	async function keepBoth() {
		if (await submission.run(() => add(clash!.file))) asking = false;
	}
	async function replace() {
		const { file, with: old } = clash!;
		await ledfx.api.replacePicture(old.path, file);
		await read();
		onchange(old.path);
	}

	/** Kept while the question is up: once removed, none is chosen. */
	let asked = $state.raw<Picture>();
	let removing = $state(false);
	let use = $state.raw<Use>();
	let unread = $state<string>();
	const isUsed = $derived(!!use && Object.values(use).some(({ length }) => length > 0));
	let turns = 0;
	async function askToRemove(picture: Picture) {
		use = unread = undefined;
		asked = picture;
		removing = true;
		// Cancelled, another one can be asked about before this is answered.
		const turn = ++turns;
		const isStill = () => turn === turns;
		try {
			const answer = await ledfx.api.pictureUse(picture.path);
			if (isStill()) use = answer;
		} catch (error) {
			if (isStill()) unread = messageOf(error);
		}
	}
	async function remove() {
		await ledfx.api.removePicture(asked!.path);
		onchange('');
		await read();
	}
</script>

<Dialog.Root bind:open>
	<Dialog.Content bind:ref={content} class="flex max-h-[85dvh] flex-col sm:max-w-2xl">
		<Dialog.Header>
			<Dialog.Title>{m.picture_dialog_title()}</Dialog.Title>
			<Dialog.Description>
				{about}
				{#if accepted}{m.picture_dialog_limit({ megabytes: accepted.megabytes })}{/if}
			</Dialog.Description>
		</Dialog.Header>
		<div class="flex flex-wrap items-center gap-2">
			<Button
				bind:ref={adder}
				variant="outline"
				disabled={submission.busy}
				onclick={() => picker?.click()}
			>
				<UploadIcon />{m.picture_dialog_add()}
			</Button>
			{#if canBeNone}
				<Button variant="ghost" disabled={path === ''} onclick={() => onchange('')}>
					{none}
				</Button>
			{/if}
			{#if chosen?.isMine}
				<Button
					variant="ghost"
					class="text-muted-foreground"
					disabled={submission.busy}
					onclick={() => askToRemove(chosen)}
				>
					<Trash2Icon />{m.action_remove_name({ name: chosen.name })}
				</Button>
			{/if}
		</div>
		<ErrorText message={submission.problem} over={submission.over} />
		{#if pictures.length > MANY || search}
			<SearchField
				bind:this={field}
				bind:value={search}
				label={m.picture_dialog_search()}
				placeholder={m.picture_dialog_search_all({ count: pictures.length })}
			/>
		{/if}
		<div class="-mx-4 grid min-h-0 flex-1 gap-4 overflow-y-auto px-4 pb-1">
			{#each groups as { title, items } (title)}
				<section aria-label={title}>
					<h3 class="mb-2 text-sm font-medium">{title}</h3>
					<div class="grid grid-cols-[repeat(auto-fill,minmax(6.5rem,1fr))] gap-2">
						{#each items as item (item.path)}
							<PictureTile
								small
								name={item.name}
								current={item.path === path}
								onclick={() => onchange(item.path)}
							>
								<!-- Only the chosen one moves: a page full of moving pictures is hard to look at. -->
								<Thumbnail
									path={item.path}
									version={item.version}
									moving={item.isMoving && item.path === path && !preferences.previewsPaused}
									class="aspect-square w-full"
								/>
							</PictureTile>
						{/each}
					</div>
				</section>
			{:else}
				{#if search}
					<NoMatch text={m.picture_dialog_none({ search })} {showAll} />
				{/if}
			{/each}
		</div>
	</Dialog.Content>
</Dialog.Root>

<input
	bind:this={picker}
	type="file"
	accept={accepted?.endings.join()}
	class="hidden"
	aria-label={m.picture_dialog_file()}
	onchange={({ currentTarget }) => {
		const file = currentTarget.files?.[0];
		currentTarget.value = ''; // so that the same file can be chosen again
		if (file) void choose(file);
	}}
/>
<ConfirmDialog
	bind:open={asking}
	title={m.picture_dialog_replace_title({ name: clash?.with.name ?? '' })}
	description={m.picture_dialog_replace_about()}
	action={m.action_replace()}
	confirm={replace}
	onclosed={() => keepFocus(goOn)}
>
	<Button variant="outline" size="lg" disabled={submission.busy} onclick={keepBoth}>
		{m.picture_dialog_keep_both()}
	</Button>
</ConfirmDialog>
<RemoveDialog
	bind:open={removing}
	name={asked?.name ?? ''}
	description={isUsed ? m.picture_dialog_remove_in_use() : m.picture_dialog_remove_about()}
	canConfirm={!!use}
	{remove}
	onclosed={() => keepFocus(goOn)}
>
	<ErrorText message={unread} />
	{#if use && isUsed}<UseList {use} />{/if}
</RemoveDialog>

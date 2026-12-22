<!-- The pictures that LedFx has, to choose from, to add to, and to remove your own. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import Trash2Icon from '@lucide/svelte/icons/trash-2';
	import UploadIcon from '@lucide/svelte/icons/upload';
	import type { AcceptedPictures, Picture } from '$lib/api/types';
	import { nameOfPicture, namesakeOf } from '$lib/api/v2/pictures';
	import { Button } from '$lib/components/ui/button';
	import * as Dialog from '$lib/components/ui/dialog';
	import { Input } from '$lib/components/ui/input';
	import { Submission } from '$lib/state/submission.svelte';
	import { byName } from '$lib/text';
	import ConfirmDialog from '../confirm-dialog.svelte';
	import ErrorText from '../error-text.svelte';
	import PictureTile from '../picture-tile.svelte';
	import Thumbnail, { pictureReplaced } from './thumbnail.svelte';

	interface Props {
		open: boolean;
		path: string;
		onchange: (path: string) => void;
	}
	let { open = $bindable(), path, onchange }: Props = $props();
	const ledfx = useLedFx();
	const uid = $props.id();

	let pictures = $state.raw<Picture[]>([]);
	const submission = new Submission();
	const read = async () => {
		pictures = (await ledfx.api.pictures()).toSorted(byName);
	};
	let accepted = $state.raw<AcceptedPictures>();
	$effect(() => {
		if (!open) return;
		void submission.run(async () => {
			[accepted] = await Promise.all([ledfx.api.acceptedPictures(), read()]);
		});
	});

	const chosen = $derived(pictures.find((each) => each.path === path));
	const groups = $derived(
		[
			{ title: m.picture_dialog_yours(), items: pictures.filter(({ isMine }) => isMine) },
			{ title: m.picture_dialog_ledfx(), items: pictures.filter(({ isMine }) => !isMine) }
		].filter(({ items }) => items.length > 0)
	);
	const isWeb = (text: string) => /^https?:\/\//.test(text);

	let picker = $state<HTMLInputElement>();
	/** One whose name is taken: it waits for what to do with it. */
	let clash = $state.raw<{ file: File; with: Picture }>();
	let asking = $state(false);
	function choose(file: File) {
		const namesake = namesakeOf(file, pictures);
		if (!namesake) return void submission.run(() => add(file));
		clash = { file, with: namesake };
		asking = true;
	}
	async function add(file: File) {
		const added = await ledfx.api.addPicture(file);
		await read();
		onchange(added);
	}
	async function keepBoth() {
		if (await submission.run(() => add(clash!.file))) asking = false;
	}
	async function replace() {
		const { file, with: old } = clash!;
		pictureReplaced(await ledfx.api.replacePicture(old.path, file));
		await read();
		onchange(old.path);
	}

	let removing = $state(false);
	async function remove() {
		await ledfx.api.removePicture(chosen!.path);
		onchange('');
		await read();
	}
</script>

<Dialog.Root bind:open>
	<Dialog.Content class="flex max-h-[85dvh] flex-col sm:max-w-2xl">
		<Dialog.Header>
			<Dialog.Title>{m.picture_dialog_title()}</Dialog.Title>
			<Dialog.Description>
				{m.picture_dialog_about()}
				{#if accepted}{m.picture_dialog_limit({ megabytes: accepted.megabytes })}{/if}
			</Dialog.Description>
		</Dialog.Header>
		<div class="flex flex-wrap items-center gap-2">
			<Button variant="outline" disabled={submission.busy} onclick={() => picker?.click()}>
				<UploadIcon />{m.picture_dialog_add()}
			</Button>
			<Button variant="ghost" disabled={path === ''} onclick={() => onchange('')}>
				{m.shared_effects_own()}
			</Button>
			{#if chosen?.isMine}
				<Button
					variant="ghost"
					class="text-muted-foreground"
					disabled={submission.busy}
					onclick={() => (removing = true)}
				>
					<Trash2Icon />{m.picture_dialog_remove({ name: chosen.name })}
				</Button>
			{/if}
		</div>
		<ErrorText message={submission.problem} />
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
									moving={item.isMoving && item.path === path}
									class="aspect-square w-full"
								/>
							</PictureTile>
						{/each}
					</div>
				</section>
			{/each}
		</div>
		<div class="grid gap-1.5 border-t pt-4">
			<label for="{uid}-address" class="text-sm">{m.picture_dialog_address()}</label>
			<Input
				id="{uid}-address"
				type="url"
				placeholder={m.picture_dialog_address_start()}
				autocomplete="off"
				value={isWeb(path) ? path : ''}
				oninput={(event) => event.stopPropagation()}
				onchange={({ currentTarget }) => {
					const address = currentTarget.value.trim();
					if (isWeb(address)) onchange(address);
				}}
			/>
			<p class="text-sm text-muted-foreground">{m.picture_dialog_copy()}</p>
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
		if (file) choose(file);
	}}
/>
<ConfirmDialog
	bind:open={asking}
	title={m.picture_dialog_replace_title({ name: clash?.with.name ?? '' })}
	description={m.picture_dialog_replace_about()}
	action={m.action_replace()}
	confirm={replace}
>
	<Button variant="outline" size="lg" disabled={submission.busy} onclick={keepBoth}>
		{m.picture_dialog_keep_both()}
	</Button>
</ConfirmDialog>
<ConfirmDialog
	bind:open={removing}
	title={m.remove_title({ name: nameOfPicture(path) })}
	description={m.picture_dialog_remove_about()}
	confirm={remove}
/>

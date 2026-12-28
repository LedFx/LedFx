<!-- Which scenes a playlist plays, in which order, and how long. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import { toast } from 'svelte-sonner';
	import type { Playlist, PlaylistItem, Scene } from '$lib/api/types';
	import { SECONDS_LIMITS } from '$lib/api/v2/playlists';
	import { Button } from '$lib/components/ui/button';
	import * as DropdownMenu from '$lib/components/ui/dropdown-menu';
	import { Label } from '$lib/components/ui/label';
	import { Switch } from '$lib/components/ui/switch';
	import { outsideLimits } from '$lib/schema/limits';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { ListDraft } from '$lib/state/list-draft.svelte';
	import { Submission } from '$lib/state/submission.svelte';
	import { byName } from '$lib/text';
	import ErrorText from './error-text.svelte';
	import RowActions from './row-actions.svelte';
	import SaveForm from './save-form.svelte';
	import ScenePicture from './scene-picture.svelte';
	import NumberInput from './schema-form/number-input.svelte';

	let { playlist }: { playlist: Playlist } = $props();
	const ledfx = useLedFx();

	const draft = new ListDraft(() => playlist.items);
	const submission = new Submission();
	let switched = $state<boolean>();
	const every = $derived(switched ?? playlist.every);
	/** Gone, and still in the list. */
	const isGone = $derived(draft.items.some(({ scene }) => playlist.missing.includes(scene)));
	const isChanged = $derived(draft.isChanged || switched !== undefined);
	const outside = $derived(
		draft.items.map(({ seconds }) => outsideLimits(seconds, SECONDS_LIMITS))
	);

	function discard() {
		draft.discard();
		switched = undefined;
		submission.clear();
	}
	/** A reason is said of a place in the list: moving or removing puts another scene there. */
	const forgetReasons = () => submission.forget(...draft.items.map((_, at) => `items.${at}`));
	async function save() {
		const items = draft.items.map(({ scene, seconds }) => ({ scene, seconds }));
		const saved = await submission.run(() =>
			ledfx.api.savePlaylist(every ? { every } : { items }, playlist.id)
		);
		if (saved) {
			discard();
			toast.success(m.shared_saved());
		}
	}
</script>

<SaveForm
	label={m.playlist_scenes_label()}
	{submission}
	problem={submission.unplaced(
		(key) => !every && draft.items.some((_, at) => key === `items.${at}`)
	)}
	canSave={isChanged && (every || (draft.items.length > 0 && !outside.some(Boolean)))}
	isUnsaved={isChanged}
	isStale={draft.isStale}
	onsave={save}
	ondiscard={discard}
>
	<Label class="justify-between pb-4 font-normal">
		{m.playlist_scenes_every()}
		<Switch bind:checked={() => every, (value) => (switched = value)} />
	</Label>
	{#if !every}
		{#if isGone}
			<p class="border-t py-4 text-sm">
				{m.playlist_scenes_gone()}
			</p>
		{/if}
		<ol class="divide-y border-t">
			{#each draft.items as item, at (item.key)}
				{@render row(item, at, ledfx.scene(item.scene))}
			{:else}
				<li class="py-4 text-sm text-muted-foreground">
					{m.playlist_scenes_none()}
				</li>
			{/each}
		</ol>
		<div class="flex justify-end border-t pt-4">
			<DropdownMenu.Root>
				<DropdownMenu.Trigger>
					{#snippet child({ props })}
						<Button {...props} variant="outline"><PlusIcon />{m.playlist_scenes_add()}</Button>
					{/snippet}
				</DropdownMenu.Trigger>
				<DropdownMenu.Content align="end" class="max-h-80 w-56 overflow-y-auto">
					{#each ledfx.scenes.toSorted(byName) as { id, name } (id)}
						<DropdownMenu.Item onSelect={() => draft.add({ scene: id, seconds: null })}>
							{name}
						</DropdownMenu.Item>
					{/each}
				</DropdownMenu.Content>
			</DropdownMenu.Root>
		</div>
	{/if}
	<!-- Its room is there before it plays: "Save" is below. -->
	<p
		class={[
			'pt-4 text-sm text-muted-foreground',
			ledfx.player?.playlist !== playlist.id && 'invisible'
		]}
	>
		{m.playlist_scenes_playing()}
	</p>
</SaveForm>

{#snippet row({ seconds }: PlaylistItem, at: number, scene: Scene | undefined)}
	<li
		class="flex flex-wrap items-center gap-x-3 gap-y-2 py-3"
		oninput={() => submission.forget(`items.${at}`)}
	>
		<div class="h-8 w-14 shrink-0 overflow-hidden rounded-sm bg-stage">
			{#if scene}<ScenePicture {scene} />{/if}
		</div>
		<span class="min-w-24 flex-1 truncate text-sm font-medium">
			{scene?.name ?? m.shared_removed_scene()}
		</span>
		<div class="flex items-center gap-1">
			<NumberInput
				aria-label={m.playlist_scenes_seconds({ place: at + 1 })}
				value={seconds}
				nullable
				min={SECONDS_LIMITS.min}
				max={SECONDS_LIMITS.max}
				aria-invalid={outside[at] || submission.fields[`items.${at}`] ? true : undefined}
				placeholder={String(playlist.seconds)}
				class="w-18"
				onchange={(value) => {
					submission.forget(`items.${at}`);
					draft.set(at, { seconds: value });
				}}
			/>
			<span class="mr-1 text-sm text-muted-foreground" aria-hidden="true">
				{m.playlist_scenes_unit()}
			</span>
			<RowActions
				upLabel={m.playlist_scenes_up({ place: at + 1 })}
				downLabel={m.playlist_scenes_down({ place: at + 1 })}
				removeLabel={m.playlist_scenes_remove({ place: at + 1 })}
				isFirst={at === 0}
				isLast={at === draft.items.length - 1}
				onmove={(by) => {
					forgetReasons();
					draft.move(at, by);
				}}
				onremove={() => {
					forgetReasons();
					draft.remove(at);
				}}
			/>
		</div>
		<ErrorText message={outside[at] ?? submission.fields[`items.${at}`]} class="w-full text-xs" />
	</li>
{/snippet}

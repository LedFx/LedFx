<!-- Shows a picture that an effect uses, and opens the others. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import { isAt, isCover, isFromWeb, nameOfPicture } from '$lib/api/v2/pictures';
	import { connection } from '$lib/state/connection.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { PictureList } from '$lib/state/picture-list.svelte';
	import type { ControlProps } from './control-props';
	import PictureDialog from './picture-dialog.svelte';
	import Thumbnail from './thumbnail.svelte';

	interface Props extends ControlProps {
		labelledby: string;
	}
	let { id, labelledby, value, disabled, onchange, ...rest }: Props = $props();
	const ledfx = useLedFx();

	let open = $state(false);
	const path = $derived(typeof value === 'string' ? value : '');

	const list = new PictureList(ledfx);
	$effect(() => {
		void connection.times; // what changed while LedFx was away was not told
		return list.follow();
	});
	const pictures = $derived(list.all);

	const isOfSong = $derived(isCover(path));
	const cover = $derived(isOfSong ? ledfx.nowPlaying?.cover : undefined);

	const chosen = $derived(pictures?.find((each) => isAt(path, each)));
	let isMissing = $state(false);
	const note = $derived.by(() => {
		// An older page or another client gave it. It stays until another is chosen.
		if (isFromWeb(path)) return m.picture_control_from_web();
		if (isMissing && !chosen) return m.picture_control_gone();
	});
</script>

<button
	type="button"
	{id}
	{disabled}
	{...rest}
	aria-labelledby="{labelledby} {id}-name"
	aria-haspopup="dialog"
	class="flex min-w-0 items-center gap-3 rounded-md border p-2 text-left text-sm hover:border-ring"
	onclick={() => (open = true)}
>
	{#if cover}
		<img src={cover} alt="" class="size-12 shrink-0 rounded-sm bg-stage object-contain" />
	{:else}
		<!-- Not before its version is known: the browser may still have one that has gone since. -->
		<Thumbnail
			path={pictures && !isOfSong ? path : ''}
			version={chosen?.version}
			bind:isMissing
			class="size-12 shrink-0 rounded-sm"
		/>
	{/if}
	<span id="{id}-name" class="min-w-0" title={isOfSong ? undefined : path}>
		<span class="block truncate">
			{#if isOfSong}
				{m.picture_control_cover()}
			{:else}
				{path ? (chosen?.name ?? nameOfPicture(path)) : m.shared_effects_own()}
			{/if}
		</span>
		{#if note}<span class="block text-muted-foreground">{note}</span>{/if}
	</span>
</button>
<PictureDialog bind:open {path} {list} {onchange} />

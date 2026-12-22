<!-- Shows a picture that an effect uses, and opens the others. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import type { Picture } from '$lib/api/types';
	import { isFromWeb, nameOfPicture } from '$lib/api/v2/pictures';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { byName } from '$lib/text';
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

	let pictures = $state.raw<Picture[]>();
	const read = async () => {
		pictures = (await ledfx.api.pictures()).toSorted(byName);
	};
	$effect(() => {
		// Without the list it still shows what is chosen. The dialog says why there is none.
		const follow = () => void read().catch(() => (pictures ??= []));
		follow();
		return ledfx.onPicturesChanged(follow);
	});

	const chosen = $derived(pictures?.find((each) => each.path === path));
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
	<!-- Not before its version is known: the browser may still have one that has gone since. -->
	<Thumbnail
		path={pictures ? path : ''}
		version={chosen?.version}
		bind:isMissing
		class="size-12 shrink-0 rounded-sm"
	/>
	<span id="{id}-name" class="min-w-0" title={path}>
		<span class="block truncate">
			{path ? (chosen?.name ?? nameOfPicture(path)) : m.shared_effects_own()}
		</span>
		{#if note}<span class="block text-muted-foreground">{note}</span>{/if}
	</span>
</button>
<PictureDialog bind:open {path} pictures={pictures ?? []} {read} {onchange} />

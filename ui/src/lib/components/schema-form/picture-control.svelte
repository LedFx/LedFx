<!-- Shows a picture that an effect uses, and opens the others. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import { nameOfPicture } from '$lib/api/v2/pictures';
	import type { ControlProps } from './control-props';
	import PictureDialog from './picture-dialog.svelte';
	import Thumbnail from './thumbnail.svelte';

	interface Props extends ControlProps {
		labelledby: string;
	}
	let { id, labelledby, value, disabled, onchange, ...rest }: Props = $props();

	let open = $state(false);
	const path = $derived(typeof value === 'string' ? value : '');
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
	<Thumbnail {path} class="size-12 shrink-0 rounded-sm" />
	<span id="{id}-name" class="truncate" title={path}>
		{path ? nameOfPicture(path) : m.shared_effects_own()}
	</span>
</button>
<PictureDialog bind:open {path} {onchange} />

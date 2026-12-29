<!-- A gradient made of a picture's colors: choose the picture, then how strong. -->
<script lang="ts">
	import { onDestroy } from 'svelte';
	import ImageIcon from '@lucide/svelte/icons/image';
	import type { CoverStyle } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { PictureList } from '$lib/state/picture-list.svelte';
	import { Submission } from '$lib/state/submission.svelte';
	import CoverStylePicker from '../cover-style.svelte';
	import ErrorText from '../error-text.svelte';
	import PictureDialog from './picture-dialog.svelte';

	let { onchange }: { onchange: (css: string) => void } = $props();
	const ledfx = useLedFx();
	const list = new PictureList(ledfx);
	const submission = new Submission();

	let open = $state(false);
	let gradients = $state.raw<Record<CoverStyle, string>>();
	let style = $state<CoverStyle>();
	function choose(key: CoverStyle) {
		style = key;
		onchange(gradients![key]);
	}
	// Closed before LedFx answers, the editor has nobody to tell.
	let isGone = false;
	onDestroy(() => (isGone = true));
	async function read(path: string) {
		open = false;
		await submission.run(async () => {
			const made = await ledfx.api.pictureGradients(path);
			if (isGone) return;
			gradients = made;
			choose('led_punchy');
		});
	}
</script>

<Button variant="outline" class="w-fit" disabled={submission.busy} onclick={() => (open = true)}>
	<ImageIcon />{m.picture_colors_choose()}
</Button>
<ErrorText message={submission.problem} over={submission.over} />
{#if gradients}
	<CoverStylePicker {gradients} chosen={style} onchoose={choose} />
{/if}
<PictureDialog bind:open path="" {list} canBeNone={false} onchange={read} />

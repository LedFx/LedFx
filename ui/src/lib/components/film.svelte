<!-- A ready-made effect as it runs on a strip or a matrix. It stands still while previews are paused. -->
<script lang="ts">
	import type { EffectRecipe } from '$lib/api/types';
	import { FILM } from '$lib/effects/film-sizes';
	import { FILMS } from '$lib/effects/films';
	import { preferences } from '$lib/state/preferences.svelte';

	let { recipe }: { recipe: EffectRecipe } = $props();

	const url = $derived(FILMS.get(recipe.id));
	const { columns, rows, frames } = $derived(FILM[recipe.suits === 'matrix' ? 'matrix' : 'strip']);
</script>

{#if url}
	<span
		aria-hidden="true"
		class={[
			'film mb-1 block w-full rounded-md bg-stage [image-rendering:pixelated]',
			rows === 1 && 'h-6'
		]}
		style:aspect-ratio={rows === 1 ? undefined : columns / rows}
		style:background-image="url({url})"
		style:background-size="100% {frames * 100}%"
		style:animation-duration="{FILM.seconds}s"
		style:animation-timing-function="steps({frames}, jump-none)"
		style:animation-play-state={preferences.previewsPaused ? 'paused' : 'running'}
	></span>
{/if}

<style>
	.film {
		animation: film linear infinite;
	}
	@keyframes film {
		from {
			background-position-y: 0%;
		}
		to {
			background-position-y: 100%;
		}
	}
</style>

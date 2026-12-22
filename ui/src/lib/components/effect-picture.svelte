<!-- What an effect looks like, recorded by scripts/effect-pictures.ts. Dark when there is no picture. -->
<script lang="ts">
	import { effects, columns } from '$lib/effects/pictures.json';
	import sheet from '$lib/effects/pictures.png';

	let { type, class: className }: { type: string; class?: string } = $props();

	const rows = Math.ceil(effects.length / columns);
	const index = $derived(effects.indexOf(type));
	const share = (position: number, count: number) =>
		count > 1 ? `${(position / (count - 1)) * 100}%` : '0%';
</script>

<span
	aria-hidden="true"
	class={['block aspect-2/1 bg-stage [image-rendering:pixelated]', className]}
	style:background-image={index < 0 ? undefined : `url(${sheet})`}
	style:background-size="{columns * 100}% {rows * 100}%"
	style:background-position="{share(index % columns, columns)}
	{share(Math.floor(index / columns), rows)}"
></span>

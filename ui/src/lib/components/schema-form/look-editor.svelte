<!-- What a saved colour or gradient looks like. Every change is reported at once. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import type { SwatchKind } from '$lib/api/types';
	import { hexOf } from '$lib/schema/gradient';
	import ColorInput from './color-input.svelte';
	import GradientEditor from './gradient-editor.svelte';

	/** css: where to start. */
	let { kind, css, onchange }: { kind: SwatchKind; css: string; onchange: (css: string) => void } =
		$props();
</script>

{#if kind === 'colors'}
	<ColorInput label={m.look_editor_colour()} value={hexOf(css) ?? '#000000'} {onchange} />
{:else}
	<GradientEditor {css} {onchange} />
{/if}

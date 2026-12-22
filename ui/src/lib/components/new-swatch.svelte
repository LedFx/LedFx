<!-- Makes a colour or gradient under a name. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import type { SwatchKind } from '$lib/api/types';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import NameDialog from './name-dialog.svelte';
	import LookEditor from './schema-form/look-editor.svelte';

	interface Props {
		open: boolean;
		kind: SwatchKind;
		/** The look to begin with. */
		start?: string;
	}
	let { open = $bindable(), kind, start }: Props = $props();
	const ledfx = useLedFx();

	const START = {
		colors: '#ff0000',
		gradients: 'linear-gradient(90deg, rgb(255, 0, 0) 0%, rgb(0, 0, 255) 100%)'
	};
	let mixed = $state<string>();
	const css = $derived(mixed ?? start ?? START[kind]);

	async function save(name: string) {
		await ledfx.api.addSwatch(kind, name, css);
	}
</script>

<NameDialog
	bind:open
	title={kind === 'colors' ? m.shared_new_colour() : m.shared_new_gradient()}
	taken={ledfx.palette[kind].map(({ name }) => name)}
	{save}
	onclosed={() => (mixed = undefined)}
>
	<LookEditor {kind} {css} onchange={(css) => (mixed = css)} />
</NameDialog>

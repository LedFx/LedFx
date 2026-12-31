<!-- A part of a page under its heading, with what acts on all of it at the heading's right. -->
<script lang="ts">
	import type { Snippet } from 'svelte';
	import type { HTMLAttributes } from 'svelte/elements';
	import SteadyText from './steady-text.svelte';

	interface Props extends Omit<HTMLAttributes<HTMLElement>, 'title'> {
		title: string;
		/** A sentence below the heading. */
		about?: string;
		/** What that sentence can change to by itself. */
		aboutOthers?: readonly string[];
		actions?: Snippet;
		children?: Snippet;
	}
	let { title, about, aboutOthers = [], actions, children, ...rest }: Props = $props();
	const uid = $props.id();
</script>

<!-- A name of its own says more than the heading does. -->
<section aria-labelledby={rest['aria-label'] ? undefined : `${uid}-title`} {...rest}>
	<div class={['flex flex-wrap items-center justify-between gap-2', !about && 'mb-3']}>
		<h2 id="{uid}-title" class="text-base font-medium">{title}</h2>
		{#if actions}<div class={['-mt-1.5', !about && '-mb-1.5']}>{@render actions()}</div>{/if}
	</div>
	{#if about}
		<p class="mb-3 max-w-prose text-sm wrap-anywhere text-muted-foreground">
			<SteadyText others={aboutOthers}>{about}</SteadyText>
		</p>
	{/if}
	{@render children?.()}
</section>

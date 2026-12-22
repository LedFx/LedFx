<!-- From a picker to the page of the saved colours and gradients. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import ArrowRightIcon from '@lucide/svelte/icons/arrow-right';
	import { Button } from '$lib/components/ui/button';
	import { href } from '$lib/router.svelte';
</script>

<Button variant="ghost" class="justify-start text-muted-foreground" href={href({ name: 'colors' })}>
	<ArrowRightIcon />{m.all_colours_link()}
</Button>

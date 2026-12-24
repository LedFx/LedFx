<!-- The track that plays, and the way to have it on the lights. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import Track from './track.svelte';
</script>

<div class="grid gap-4">
	<Track />
	<a href={href({ name: 'now-playing' })} class="justify-self-start text-sm text-link">
		{m.what_plays_on_lights()}
	</a>
</div>

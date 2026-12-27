<!-- Says once that LedFx has updated itself. -->
<script lang="ts">
	import { toast } from 'svelte-sonner';
	import { m } from '$lib/paraglide/messages.js';
	import { connection } from '$lib/state/connection.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { preferences } from '$lib/state/preferences.svelte';

	const ledfx = useLedFx();
	$effect(() => {
		const last = ledfx.updates?.last_install;
		if (!last?.succeeded || last.started_at === preferences.readInstall) return;
		// The page of the old LedFx is about to load itself again, and the message would go with it.
		if (connection.times > 1) return;
		preferences.markInstallRead(last.started_at);
		toast.success(m.update_done({ version: last.to_version }));
	});
</script>

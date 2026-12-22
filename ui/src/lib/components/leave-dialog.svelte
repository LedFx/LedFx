<!-- Asks before a link or Back leaves unsaved changes behind. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import { router } from '$lib/router.svelte';
	import ConfirmDialog from './confirm-dialog.svelte';
</script>

<ConfirmDialog
	bind:open={
		() => router.leaving !== undefined,
		(open) => {
			if (!open) router.stay();
		}
	}
	title={m.leave_dialog_title()}
	description={m.leave_dialog_about()}
	action={m.leave_dialog_leave()}
	cancel={m.leave_dialog_stay()}
	confirm={async () => router.leave()}
/>

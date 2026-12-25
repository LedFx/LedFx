<!--
	LedFx's logo. The drawing for small sizes has bigger letters. The size comes from the class.
	Both, and the icons in public/static/icons, are copies: https://github.com/LedFx/branding has the originals.
-->
<script lang="ts">
	import icon from '$lib/brand/icon.svg';
	import small from '$lib/brand/icon-small.svg';

	let { class: className = 'size-7', large = false }: { class?: string; large?: boolean } =
		$props();
</script>

<img src={large ? icon : small} alt="" width="512" height="512" class={['shrink-0', className]} />

<!-- LedFx's mark, from ledfx_assets/logo_path.svg and ring.png. The size comes from the class. -->
<script lang="ts">
	let { class: className = 'size-7' }: { class?: string } = $props();
</script>

<span class={['mark block shrink-0 rounded-full', className]} aria-hidden="true">
	<svg viewBox="0 0 512 512" class="size-full">
		<circle cx="256" cy="256" r="227" fill="#2b2d31" />
		<path
			fill="#fff"
			d="M83.5 154.3H286L331 214.8 376 154.3H436.8L361.3 255.6 436.8 357H376L331 296.4 286 357H225L300.6 255.6 255.5 195H114ZM135 357H74.2L154.3 249.4 128.5 214.7H240.8L271.2 255.5H210.5Z"
		/>
	</svg>
</span>

<style>
	.mark {
		background: conic-gradient(red, yellow, lime, cyan, blue, magenta, red);
	}
</style>

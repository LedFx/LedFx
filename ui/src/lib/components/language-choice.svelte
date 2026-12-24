<!-- The language of this page, in this browser. There is nothing to choose while there is only one. -->
<script lang="ts">
	import PageSection from './page-section.svelte';
	import { toast } from 'svelte-sonner';
	import { keepLanguage } from '$lib/language';
	import { m } from '$lib/paraglide/messages.js';
	import { getLocale, locales } from '$lib/paraglide/runtime.js';
	import OptionControl from './schema-form/option-control.svelte';

	type Locale = (typeof locales)[number];
	/** Each as its own speakers call it, so that they find it. */
	const options = locales.map((value) => ({
		value,
		label: new Intl.DisplayNames([value], { type: 'language' }).of(value) ?? value
	}));
	function choose(language: Locale) {
		// The texts are read once, so the page loads again.
		if (keepLanguage(language)) location.reload();
		else toast.error(m.language_choice_failed(), { description: m.language_choice_failed_about() });
	}
</script>

{#if options.length > 1}
	<PageSection title={m.language_choice_title()}>
		<div class="grid gap-2 panel p-4 md:p-5">
			<OptionControl
				id="language-choice"
				aria-label={m.language_choice_title()}
				{options}
				value={getLocale()}
				onchange={(chosen) => choose(chosen as Locale)}
			/>
			<p class="text-sm text-muted-foreground">{m.language_choice_about()}</p>
		</div>
	</PageSection>
{/if}

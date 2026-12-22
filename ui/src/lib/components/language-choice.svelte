<!-- The language of this page, in this browser. There is nothing to choose while there is only one. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import { getLocale, locales, setLocale } from '$lib/paraglide/runtime.js';
	import OptionControl from './schema-form/option-control.svelte';

	type Locale = (typeof locales)[number];
	/** Each as its own speakers call it, so that they find it. */
	const options = locales.map((value) => ({
		value,
		label: new Intl.DisplayNames([value], { type: 'language' }).of(value) ?? value
	}));
</script>

{#if options.length > 1}
	<section aria-labelledby="language">
		<h2 id="language" class="mb-3 font-medium">{m.language_choice_title()}</h2>
		<div class="grid gap-2 panel p-4 md:p-5">
			<!-- The page loads again, in the new language. -->
			<OptionControl
				id="language-choice"
				aria-label={m.language_choice_title()}
				{options}
				value={getLocale()}
				onchange={(chosen) => void setLocale(chosen as Locale)}
			/>
			<p class="text-sm text-muted-foreground">{m.language_choice_about()}</p>
		</div>
	</section>
{/if}

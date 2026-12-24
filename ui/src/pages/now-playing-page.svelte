<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import NowPlayingUse from '$lib/components/now-playing-use.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import QuickSwitch from '$lib/components/quick-switch.svelte';
	import OptionControl from '$lib/components/schema-form/option-control.svelte';
	import { cssGradient } from '$lib/components/schema-form/palette';
	import Track from '$lib/components/track.svelte';
	import { Label } from '$lib/components/ui/label';
	import { PICTURE_STYLES } from '$lib/picture-styles';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';

	const ledfx = useLedFx();

	const PLAYERS = m.now_playing_players();
	/** On a Mac, LedFx asks no players, but the switch also counts for the covers of Soloist's songs. */
	const hasPlayers = $derived(
		ledfx.system?.features.local_players ||
			ledfx.integrations.some(({ type }) => type === 'spotify')
	);
	/** What LedFx writes a title with. */
	const textEffect = $derived(ledfx.nowPlayingEffects.track_text);
	// The effect's own defaults are what it uses without a preset.
	const presets = $derived(textEffect ? ledfx.presetsOf(textEffect).list.slice(1) : []);
</script>

<PageHeader
	back={{ to: href({ name: 'audio' }), label: m.page_audio() }}
	title={m.page_now_playing()}
	summary={m.now_playing_about()}
/>

{#if ledfx.nowPlaying}
	<div class="grid max-w-xl grid-cols-1 gap-6">
		<div class="panel p-4 md:p-5"><Track /></div>
		{#if hasPlayers}
			<section class="flex items-center gap-4 panel p-4 md:p-5" aria-label={PLAYERS}>
				<div class="min-w-0 flex-1 text-sm">
					<h2 class="text-base font-medium">{PLAYERS}</h2>
					<p class="text-muted-foreground">
						{m.now_playing_players_about()}
					</p>
				</div>
				<QuickSwitch
					name={PLAYERS}
					isOn={ledfx.nowPlaying.asksPlayers}
					turn={ledfx.api.setPlayersAsked}
				/>
			</section>
		{/if}
		<NowPlayingUse
			use="gradient"
			title={m.now_playing_colours_title()}
			about={m.now_playing_colours_about()}
			isForAll
		>
			{#snippet children(values, set)}
				<div role="radiogroup" aria-label={m.now_playing_colours()} class="grid grid-cols-3 gap-3">
					{#each PICTURE_STYLES as { key, label } (key)}
						<label
							class="grid cursor-pointer gap-2 rounded-lg border p-3 text-sm has-checked:border-primary has-focus-visible:ring-2"
						>
							<span
								class="h-5 rounded-sm bg-muted"
								style:background={cssGradient(ledfx.nowPlaying?.gradients[key] ?? '')}
							></span>
							<span class="flex items-center gap-2">
								<input
									type="radio"
									name="style"
									class="accent-primary"
									checked={values.variant === key}
									onchange={() => set('variant', key)}
								/>
								{label()}
							</span>
						</label>
					{/each}
				</div>
			{/snippet}
		</NowPlayingUse>
		<NowPlayingUse
			use="track_text"
			title={m.now_playing_track_title()}
			about={m.now_playing_track_about()}
		>
			{#snippet children(values, set, uid)}
				<div class={['grid gap-2', presets.length === 0 && !values.preset_id && 'hidden']}>
					<Label for="{uid}-preset">
						{m.now_playing_track_look({ effect: ledfx.effectName(textEffect ?? '') })}
					</Label>
					<OptionControl
						id="{uid}-preset"
						options={presets.map(({ id, name }) => ({ value: id, label: name }))}
						empty={null}
						value={values.preset_id}
						onchange={(value) => set('preset_id', value)}
					/>
				</div>
			{/snippet}
		</NowPlayingUse>
		<NowPlayingUse
			use="album_art"
			title={m.now_playing_cover_title()}
			about={m.now_playing_cover_about()}
		/>
	</div>
{/if}

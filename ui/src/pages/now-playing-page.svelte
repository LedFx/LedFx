<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import CoverStyle from '$lib/components/cover-style.svelte';
	import NowPlayingUse from '$lib/components/now-playing-use.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import PageSection from '$lib/components/page-section.svelte';
	import SongMoments from '$lib/components/song-moments.svelte';
	import SwitchBox from '$lib/components/switch-box.svelte';
	import OptionControl from '$lib/components/schema-form/option-control.svelte';
	import Track from '$lib/components/track.svelte';
	import { Label } from '$lib/components/ui/label';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';

	const ledfx = useLedFx();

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
			<SwitchBox
				title={m.now_playing_players()}
				about={m.now_playing_players_about()}
				isOn={ledfx.nowPlaying.asksPlayers}
				turn={ledfx.api.setPlayersAsked}
			/>
		{/if}
		<NowPlayingUse
			use="gradient"
			title={m.now_playing_colors_title()}
			about={m.now_playing_colors_about()}
			isForAll
		>
			{#snippet children(values, set)}
				<CoverStyle
					gradients={ledfx.nowPlaying?.gradients ?? {}}
					chosen={values.variant}
					onchoose={(style) => set('variant', style)}
				/>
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
		<PageSection title={m.song_moments_list()} about={m.song_moments_list_about()}>
			<SongMoments />
		</PageSection>
	</div>
{/if}

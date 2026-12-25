<!-- The moments in songs at which LedFx starts a scene. The song that plays gives new ones. -->
<script lang="ts">
	import { Reading } from '$lib/state/reading.svelte';
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import type { Integration, NewSongMoment, SceneId, SongMoment } from '$lib/api/types';
	import { nameOfSong } from '$lib/api/v2/song-moments';
	import { Label } from '$lib/components/ui/label';
	import { m } from '$lib/paraglide/messages.js';
	import { asTime, positionAt } from '$lib/progress';
	import { keepFocusIn } from '$lib/focus';
	import { href } from '$lib/router.svelte';
	import { connection } from '$lib/state/connection.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { byName } from '$lib/text';
	import ConfirmDialog from './confirm-dialog.svelte';
	import ErrorText from './error-text.svelte';
	import LinkList from './link-list.svelte';
	import OptionControl from './schema-form/option-control.svelte';
	import PlayTime from './play-time.svelte';
	import WhatPlays from './what-plays.svelte';

	/** On the page of an integration, what plays shows above the list. */
	let { of: integration }: { of?: Integration } = $props();
	const ledfx = useLedFx();
	const uid = $props.id();

	let moments = $state.raw<SongMoment[]>();
	const reading = new Reading(async () => {
		moments = await ledfx.api.songMoments();
	});
	$effect(() => {
		void connection.times; // what changed while LedFx was gone
		void reading.read();
		return ledfx.onSongMomentsChanged(reading.read);
	});

	const track = $derived(ledfx.nowPlaying?.track);
	let playing = $state<HTMLElement>();
	// It goes when the song does.
	$effect.pre(() => {
		if (!track) keepFocusIn(playing);
	});
	const cantAdd = $derived.by(() => {
		if (ledfx.scenes.length === 0) return noScenes;
		if (!track) return m.song_moments_no_song();
		if (!placeOf(track)) return m.song_moments_no_place();
	});

	type Place = Omit<NewSongMoment, 'scene'>;
	let choosing = $state(false);
	/** One that is there already, or where the song was as the button was pressed. */
	let chosen = $state.raw<SongMoment | Place>();
	let scene = $state<SceneId>();
	function edit(moment?: SongMoment) {
		chosen = moment ?? placeOf(track);
		scene = moment?.scene;
		choosing = chosen !== undefined;
	}
	function placeOf(track: NonNullable<typeof ledfx.nowPlaying>['track']): Place | undefined {
		if (!track?.song || !track.progress) return;
		return { song: track.song, position: positionAt(track.progress, performance.now()) };
	}
	const save = () =>
		reading.change(
			'id' in chosen!
				? ledfx.api.setSceneOfMoment(chosen.id, scene!)
				: ledfx.api.addSongMoment({ ...chosen!, scene: scene! })
		);

	const labelOf = ({ song, position }: SongMoment | Place) =>
		m.song_moments_at({
			time: asTime(position),
			song: typeof song === 'string' ? song : nameOfSong(song)
		});
	const summaryOf = ({ scene }: SongMoment) =>
		m.song_moments_starts({ scene: ledfx.scene(scene)?.name ?? m.shared_removed_scene() });
</script>

{#snippet time()}
	{#if track}<PlayTime progress={track.progress} isPaused={track.isPaused} />{/if}
{/snippet}

{#snippet noScenes()}
	<ParaglideMessage message={m.song_moments_no_scenes}>
		{#snippet link({ children })}
			<a href={href({ name: 'scenes' })} class="text-link">{@render children?.()}</a>
		{/snippet}
	</ParaglideMessage>
{/snippet}

<div class="panel">
	{#if integration && track}
		<div bind:this={playing} class="grid grid-cols-1 gap-3 border-b p-4 md:px-5">
			<WhatPlays />
			{#if ledfx.audio.state === 'silent' && !track.isPaused}
				<p class="text-sm text-muted-foreground">
					<ParaglideMessage message={m.song_moments_deaf}>
						{#snippet link({ children })}
							<a href={href({ name: 'audio' })} class="text-link">{@render children?.()}</a>
						{/snippet}
					</ParaglideMessage>
				</p>
			{/if}
		</div>
	{/if}
	<ErrorText message={reading.problem} class="p-4" />
	<LinkList
		links={moments}
		failed={reading.problem !== undefined}
		about={(moment) => ({ label: labelOf(moment), summary: summaryOf(moment) })}
		empty={m.song_moments_empty()}
		add={m.song_moments_add()}
		{cantAdd}
		beside={integration ? undefined : time}
		{edit}
		remove={(moment) => reading.change(ledfx.api.removeSongMoment(moment.id))}
		removeAbout={m.song_moments_remove_about()}
	/>
</div>
<ConfirmDialog
	bind:open={choosing}
	title={m.song_moments_title()}
	description={chosen ? labelOf(chosen) : ''}
	saves
	canConfirm={scene !== undefined}
	confirm={save}
>
	<div class="grid gap-2">
		<Label for="{uid}-scene">{m.song_moments_scene()}</Label>
		<OptionControl
			id="{uid}-scene"
			placeholder={m.song_moments_choose()}
			options={ledfx.scenes.toSorted(byName).map(({ id, name }) => ({ value: id, label: name }))}
			value={scene}
			onchange={(value) => (scene = value as SceneId)}
		/>
	</div>
</ConfirmDialog>

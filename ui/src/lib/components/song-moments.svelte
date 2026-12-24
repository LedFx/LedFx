<!-- The moments in songs at which LedFx starts a scene. The song that plays gives new ones. -->
<script lang="ts">
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import { messageOf } from '$lib/api/errors';
	import type { Integration, NewSongMoment, SceneId, SongMoment } from '$lib/api/types';
	import { Label } from '$lib/components/ui/label';
	import { m } from '$lib/paraglide/messages.js';
	import { asTime, positionAt } from '$lib/progress';
	import { keepFocusIn } from '$lib/focus';
	import { href } from '$lib/router.svelte';
	import { latest } from '$lib/state/latest';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { byName } from '$lib/text';
	import ConfirmDialog from './confirm-dialog.svelte';
	import ErrorText from './error-text.svelte';
	import LinkList from './link-list.svelte';
	import OptionControl from './schema-form/option-control.svelte';
	import Track from './track.svelte';

	let { of: integration }: { of: Integration } = $props();
	const ledfx = useLedFx();
	const uid = $props.id();

	let moments = $state.raw<SongMoment[]>();
	let problem = $state<string>();
	const read = latest(async () => {
		try {
			moments = await ledfx.api.songMoments(integration.id);
			problem = undefined;
		} catch (error) {
			problem = messageOf(error);
		}
	});
	$effect(() => {
		// A scene that is removed takes its moments with it.
		void [integration, ledfx.scenes];
		void read();
	});
	async function change(action: Promise<void>) {
		await action;
		await read();
	}

	const track = $derived(ledfx.nowPlaying?.track);
	let playing = $state<HTMLElement>();
	// It goes when the song does.
	$effect.pre(() => {
		if (!track) keepFocusIn(playing);
	});
	const cantAdd = $derived.by(() => {
		if (ledfx.scenes.length === 0) return noScenes;
		if (!placeOf(track)) return m.song_moments_no_song();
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
		if (!track?.spotify || !track.progress) return;
		const { id: songId, name: song } = track.spotify;
		return { songId, song, position: positionAt(track.progress, performance.now()) };
	}
	const save = () =>
		change(
			'id' in chosen!
				? ledfx.api.setSceneOfMoment(integration.id, chosen.id, scene!)
				: ledfx.api.addSongMoment(integration.id, { ...chosen!, scene: scene! })
		);

	const labelOf = ({ song, position }: SongMoment | Place) =>
		position === undefined ? song : m.song_moments_at({ time: asTime(position), song });
	function summaryOf({ scene, position }: SongMoment) {
		if (position === undefined) return m.song_moments_no_time();
		return m.song_moments_starts({ scene: ledfx.scene(scene)?.name ?? m.shared_removed_scene() });
	}
</script>

{#snippet noScenes()}
	<ParaglideMessage message={m.song_moments_no_scenes}>
		{#snippet link({ children })}
			<a href={href({ name: 'scenes' })} class="text-link">{@render children?.()}</a>
		{/snippet}
	</ParaglideMessage>
{/snippet}

<div class="panel">
	{#if track}
		<div bind:this={playing} class="grid grid-cols-1 gap-3 border-b p-4 md:px-5">
			<Track />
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
	<ErrorText message={problem} class="p-4" />
	<LinkList
		links={moments}
		failed={problem !== undefined}
		about={(moment) => ({ label: labelOf(moment), summary: summaryOf(moment) })}
		empty={m.song_moments_empty()}
		add={m.song_moments_add()}
		{cantAdd}
		{edit}
		remove={(moment) => change(ledfx.api.removeSongMoment(integration.id, moment.id))}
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

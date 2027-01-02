// What LedFx tells by itself. The rest of the app knows only this module, not the messages.
import { readFrame, type Frame } from '$lib/preview/frame';
import type { Pictured, Wanted } from '$lib/preview/previews';
import { websocketUrl } from './address';
import { valuesOf, type DmxValues } from '$lib/dmx';
import type { components } from './generated/live';
import { BINARY_LAYOUTS } from './generated/live-messages';
import { LiveSocket } from './live-socket';
import { Notices, type Notice, type Resource } from './notices';
import type { IntegrationId, LogLine, VirtualId } from './types';
import { jobChanged } from './v2/jobs';
import { liveOf, type OscLive } from './v2/osc';

export type ConnectionStatus = 'connecting' | 'ready' | 'reconnecting';

/**
 * What was read about a topic is out of date when one of these has changed. What a scene or a light
 * shows of a preset follows that preset: LedFx has no notice of its own for that.
 */
const TOPIC_OF = {
	lights: ['virtual', 'device', 'system', 'preset'],
	hubs: ['hub'],
	onNetwork: ['found_device'],
	scenes: ['scene', 'preset'],
	playlists: ['playlist', 'playlist_player'],
	venues: ['pad_set'],
	integrations: ['integration'],
	palette: ['color', 'gradient'],
	effects: ['effect'],
	audio: ['audio_device', 'sendspin_server', 'snapcast_server'],
	nowPlaying: ['now_playing'],
	config: ['config'],
	report: ['migration_report'],
	problem: ['problem_recording'],
	updates: ['update']
} satisfies Record<string, Resource[]>;

export type Topic = keyof typeof TOPIC_OF;
export const TOPICS = Object.keys(TOPIC_OF) as Topic[];

export interface FrameRate {
	/** What LedFx draws in a second, and what it aims for. */
	fps: number;
	targetFps: number;
	/** How long it takes for one, on average. */
	drawMs: number;
	/** How long after it was due LedFx began one, on average. */
	lateMs: number;
	/** What the light's devices say of themselves. Only WLED does. */
	devices: {
		/** What it is sent in a second, and what it shows. */
		sentFps: number | null;
		fps: number | null;
		/** How good its Wi-Fi is, in percent, and how strong in dBm. */
		signal: number | null;
		rssi: number | null;
		/** Its setting that lets its Wi-Fi sleep is on: frames can then arrive in bunches. */
		wifiSleeps: boolean | null;
	}[];
}

export type SongPart = NonNullable<components['schemas']['SongPartHeard']['part']>;

export interface LiveOptions {
	onStatus: (status: ConnectionStatus) => void;
	/** What is read from now on can't miss a change. */
	onReady: () => void;
}

/** By the ids of the signals. */
export interface Heard {
	/** From 0 to 1. */
	levels: Readonly<Record<string, number>>;
	/** What came since the last time, such as a kick. */
	hits: ReadonlySet<string>;
}

export class Live {
	#socket: LiveSocket;
	#notices: Notices;

	constructor({ onStatus, onReady }: LiveOptions) {
		this.#socket = new LiveSocket({
			url: websocketUrl('/api/v2/websocket'),
			onLost: () => onStatus('reconnecting')
		});
		this.#notices = new Notices(this.#socket, {
			resources: [
				...new Set<Resource>([
					...Object.values(TOPIC_OF).flat(),
					'job',
					'schema',
					'asset',
					'effect_draft',
					'song_moment',
					'control_mapping'
				])
			],
			onReady: () => {
				onStatus('ready');
				onReady();
			}
		});
		// A job is no part of the store: whoever started it follows it.
		this.#notices.on(['job'], (notices) => notices.forEach(({ id }) => jobChanged(id)));
	}

	connect = () => this.#socket.connect();
	close = () => this.#socket.close();

	onChanged(topic: Topic, listener: (notices: Notice[]) => void): () => void {
		return this.#notices.on(TOPIC_OF[topic], listener);
	}

	/** A type of effect whose schema changed or is gone. null: any may have. */
	onEffectSchemaChanged(listener: (type: string | null) => void): () => void {
		return this.#notices.on(['schema'], (notices) => {
			for (const { id } of notices) {
				const [kind, type] = id?.split('/') ?? [];
				if (id === null) listener(null);
				else if (kind === 'effect' && type) listener(type);
			}
		});
	}

	/** An effect that is being made: how it is drawn, on which light, or that it has ended. */
	onDraftChanged(id: string, listener: () => void): () => void {
		return this.#notices.on(['effect_draft'], (notices) => {
			if (notices.some((notice) => notice.id === null || notice.id === id)) listener();
		});
	}

	/** One was added, replaced or removed. */
	onPicturesChanged(listener: () => void): () => void {
		return this.#notices.on(['asset'], listener);
	}

	/** This one was replaced, removed or added again. */
	onPictureChanged(path: string, listener: () => void): () => void {
		return this.#notices.on(['asset'], (notices) => {
			if (notices.some(({ id }) => id === null || id === path)) listener();
		});
	}

	/** A moment in a song, at which a scene starts. */
	onSongMomentsChanged(listener: () => void): () => void {
		return this.#notices.on(['song_moment'], listener);
	}

	/** What a button or a fader outside LedFx does. */
	onControlsChanged(listener: () => void): () => void {
		return this.#notices.on(['control_mapping'], listener);
	}

	/** The presets of a type of effect. */
	onPresetsChanged(effect: string, listener: () => void): () => void {
		const isAbout = ({ id }: Notice) => id === null || id === effect;
		return this.#notices.on(['preset'], (notices) => {
			if (notices.some(isAbout)) listener();
		});
	}

	/**
	 * How loud each band of the sound is, from low to high: 0 to about 1. Nothing comes while LedFx
	 * doesn't listen, which it only does for effects that need sound.
	 */
	onSpectrum(listener: (bands: number[]) => void): () => void {
		return this.#socket.open(
			{ type: 'subscribe_spectrum' },
			{
				onMessage: (message) => {
					if (!(message instanceof ArrayBuffer)) return; // which bands there are
					listener([...new Float32Array(message, BINARY_LAYOUTS.SpectrumFrame.data)]);
				}
			}
		);
	}

	/** How loud the sound is, 0 to 1, ten times a second. null while LedFx hears nothing. */
	onSoundLevel(listener: (level: number | null) => void): () => void {
		return this.#socket.open(
			{ type: 'subscribe_audio_level' },
			{ onMessage: ({ level }) => listener(level) }
		);
	}

	/**
	 * The part of the song that LedFx hears, at once and at each change. null while it hears nothing:
	 * this doesn't make it listen.
	 */
	onSongPart(listener: (part: SongPart | null) => void): () => void {
		return this.#socket.open(
			{ type: 'subscribe_song_part' },
			{ onMessage: ({ part }) => listener(part) }
		);
	}

	/** What a draft hears, up to 30 times a second. Nothing comes while it hears nothing. */
	onSignals(draft_id: string, listener: (heard: Heard) => void): () => void {
		let before: Record<string, number> | undefined;
		return this.#socket.open(
			{ type: 'subscribe_signals', draft_id },
			{
				onMessage: ({ levels, hits }) => {
					const came = Object.keys(hits).filter((id) => before && hits[id] !== before[id]);
					before = hits;
					listener({ levels, hits: new Set(came) });
				}
			}
		);
	}

	/** What a lighting desk sends, at once and at each change. Nothing in it while its input is off. */
	onDmx(integration_id: IntegrationId, listener: (values: DmxValues) => void): () => void {
		return this.#socket.open(
			{ type: 'subscribe_dmx', integration_id },
			{ onMessage: ({ universes }) => listener(valuesOf(universes)) }
		);
	}

	/** The OSC messages that come, and what they did: at once and at each change. */
	onOsc(integration_id: IntegrationId, listener: (live: OscLive) => void): () => void {
		return this.#socket.open(
			{ type: 'subscribe_osc', integration_id },
			{ onMessage: ({ osc }) => listener(liveOf(osc)) }
		);
	}

	/**
	 * New lines of LedFx's log, oldest first, starting with the latest from before. "Missed" is how many
	 * were left out before these. No line comes twice, also when LedFx was gone in between.
	 */
	onLog(listener: (lines: LogLine[], missed: number) => void): () => void {
		const at = ({ time }: LogLine) => Date.parse(time);
		let latest = 0;
		let known = 0;
		return this.#socket.open(
			{ type: 'subscribe_log' },
			{
				onAnswer: () => (known = latest),
				onMessage: ({ lines, missed }) => {
					const fresh = lines.filter((line) => at(line) > known);
					latest = Math.max(latest, ...fresh.map(at));
					if (fresh.length > 0) listener(fresh, missed);
				}
			}
		);
	}

	/** About once a second, while the light is drawn. */
	onFrameRate(id: VirtualId, listener: (rate: FrameRate) => void): () => void {
		return this.#socket.open(
			{ type: 'subscribe_virtual_diagnostics', virtual_id: id },
			{
				onMessage: ({ fps, target_fps, render_ms_average, late_ms_average, devices }) =>
					listener({
						fps,
						targetFps: target_fps,
						drawMs: render_ms_average,
						lateMs: late_ms_average,
						devices: devices.map(({ sent_fps, fps, signal_percent, rssi_dbm, wifi_sleeps }) => ({
							sentFps: sent_fps,
							fps,
							signal: signal_percent,
							rssi: rssi_dbm,
							wifiSleeps: wifi_sleeps
						}))
					})
			}
		);
	}

	/** Live pictures, until the returned function is called: of a light in the colors that it gets. */
	onFrame(of: Pictured, wanted: Wanted, listener: (frame: Frame) => void): () => void {
		const { maxPixels: max_pixels, fps } = wanted;
		const size = { max_pixels, fps };
		const onMessage = (message: ArrayBuffer) => {
			const frame = readFrame(message);
			if (frame) listener(frame);
		};
		if ('device' in of) {
			return this.#socket.open(
				{ type: 'subscribe_device_preview', device_id: of.device, rows: of.rows, ...size },
				{ onMessage }
			);
		}
		return 'light' in of
			? this.#socket.open(
					{ type: 'subscribe_virtual_preview', virtual_id: of.light, part: of.part, ...size },
					{ onMessage }
				)
			: this.#socket.open(
					{ type: 'subscribe_draft_preview', draft_id: of.draft, ...size },
					{ onMessage }
				);
	}
}

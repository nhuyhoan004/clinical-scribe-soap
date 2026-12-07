export type RealtimeStatus =
  | "off"
  | "connecting"
  | "streaming"
  | "reconnecting"
  | "unavailable";

export type GeminiLiveSession = {
  token: string;
  expires_at: string;
  model: string;
  websocket_url: string;
  audio_mime_type: "audio/pcm;rate=16000";
  language_codes: string[];
  mode: "VERBATIM";
  custom_vocabulary: string[];
  rotate_after_seconds: number;
};

export type TranscriptAccumulator = {
  committed: string[];
  interim: string;
};

export const EMPTY_TRANSCRIPT: TranscriptAccumulator = { committed: [], interim: "" };

/** Gemini interim/final are independent streams and may arrive out of order. */
export function reduceTranscript(
  current: TranscriptAccumulator,
  event: { type: "interim" | "final"; text: string },
): TranscriptAccumulator {
  const text = event.text.trim();
  if (!text) return current;
  const normalized = normalize(text);
  const last = current.committed.at(-1) || "";
  const normalizedLast = normalize(last);

  if (event.type === "interim") {
    // A delayed interim for the utterance just finalized must not reappear as
    // an unstable duplicate. A genuinely new utterance is still accepted.
    if (normalized === normalizedLast || (normalizedLast && normalizedLast.endsWith(normalized))) {
      return current;
    }
    return { ...current, interim: text };
  }

  if (normalized === normalizedLast) return { ...current, interim: "" };
  return { committed: [...current.committed, text], interim: "" };
}

export function transcriptText(value: TranscriptAccumulator): string {
  return [...value.committed, value.interim].filter(Boolean).join("\n");
}

type Callbacks = {
  createSession: () => Promise<GeminiLiveSession>;
  onStatus: (status: RealtimeStatus) => void;
  onInterim: (text: string) => void;
  onFinal: (text: string) => void;
};

const MAX_BUFFERED_PCM_BYTES = 96_000; // three seconds of PCM16 mono at 16 kHz
const MAX_RECONNECT_ATTEMPTS = 5;

/** Direct browser-to-Gemini transport authenticated by a constrained token. */
export class GeminiLiveTranscriber {
  private socket: WebSocket | null = null;
  private ready = false;
  private stopped = false;
  private generation = 0;
  private reconnectAttempts = 0;
  private reconnectTimer: number | null = null;
  private rotationTimer: number | null = null;
  private pending: ArrayBuffer[] = [];
  private pendingBytes = 0;
  private messageChain = Promise.resolve();

  private readonly callbacks: Callbacks;

  constructor(callbacks: Callbacks) {
    this.callbacks = callbacks;
  }

  start(): void {
    this.stopped = false;
    void this.connect(false);
  }

  sendPcm(buffer: ArrayBuffer): void {
    if (this.ready && this.socket?.readyState === WebSocket.OPEN) {
      this.sendAudio(this.socket, buffer);
      return;
    }
    this.pending.push(buffer.slice(0));
    this.pendingBytes += buffer.byteLength;
    while (this.pendingBytes > MAX_BUFFERED_PCM_BYTES && this.pending.length) {
      const removed = this.pending.shift();
      this.pendingBytes -= removed?.byteLength || 0;
    }
  }

  endAudioStream(): void {
    if (this.ready && this.socket?.readyState === WebSocket.OPEN) {
      this.socket.send(JSON.stringify({ realtimeInput: { audioStreamEnd: true } }));
    }
  }

  stop(graceMs = 300): void {
    this.stopped = true;
    this.clearTimers();
    this.endAudioStream();
    const socket = this.socket;
    this.socket = null;
    this.ready = false;
    this.pending = [];
    this.pendingBytes = 0;
    if (!socket) return;
    window.setTimeout(() => {
      if (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING) {
        socket.close(1000, "recording-ended");
      }
    }, graceMs);
  }

  private async connect(reconnecting: boolean): Promise<void> {
    if (this.stopped) return;
    this.callbacks.onStatus(reconnecting ? "reconnecting" : "connecting");
    const generation = ++this.generation;
    let descriptor: GeminiLiveSession;
    try {
      descriptor = await this.callbacks.createSession();
    } catch {
      this.scheduleReconnect();
      return;
    }
    if (this.stopped || generation !== this.generation) return;

    const socket = new WebSocket(liveWebsocketUrl(descriptor.websocket_url, descriptor.token));
    this.socket = socket;
    this.ready = false;

    socket.onopen = () => {
      if (this.stopped || this.socket !== socket) return;
      socket.send(
        JSON.stringify({
          setup: {
            model: descriptor.model,
            generationConfig: { responseModalities: ["TEXT"] },
            inputAudioTranscription: {
              languageCodes: descriptor.language_codes,
              customVocabulary: descriptor.custom_vocabulary,
              // The backend token locks this to VERBATIM; keep the explicit
              // field here so setup cannot silently fall back to SMART.
              mode: descriptor.mode,
            },
          },
        }),
      );
    };
    socket.onmessage = (event) => {
      this.messageChain = this.messageChain.then(async () => {
        if (this.stopped || this.socket !== socket) return;
        const raw = typeof event.data === "string" ? event.data : await (event.data as Blob).text();
        const message = JSON.parse(raw) as Record<string, unknown>;
        if ("setupComplete" in message) {
          this.ready = true;
          this.reconnectAttempts = 0;
          this.callbacks.onStatus("streaming");
          this.flushPending(socket);
          this.rotationTimer = window.setTimeout(
            () => this.rotate(socket),
            descriptor.rotate_after_seconds * 1000,
          );
          return;
        }
        const serverContent = message.serverContent as Record<string, unknown> | undefined;
        const interim = serverContent?.interimInputTranscription as Record<string, unknown> | undefined;
        const final = serverContent?.inputTranscription as Record<string, unknown> | undefined;
        if (typeof interim?.text === "string") this.callbacks.onInterim(interim.text);
        if (typeof final?.text === "string") this.callbacks.onFinal(final.text);
      }).catch(() => {
        // A malformed provider frame must not break recording or later frames.
      });
    };
    socket.onerror = () => {
      // onclose performs the bounded reconnect and owns the visible state.
    };
    socket.onclose = () => {
      if (this.stopped || this.socket !== socket) return;
      this.socket = null;
      this.ready = false;
      this.scheduleReconnect();
    };
  }

  private rotate(socket: WebSocket): void {
    if (this.stopped || this.socket !== socket) return;
    this.endAudioStream();
    this.socket = null;
    this.ready = false;
    socket.close(1000, "session-rotation");
    void this.connect(true);
  }

  private scheduleReconnect(): void {
    if (this.stopped) return;
    this.reconnectAttempts += 1;
    if (this.reconnectAttempts > MAX_RECONNECT_ATTEMPTS) {
      this.callbacks.onStatus("unavailable");
      return;
    }
    this.callbacks.onStatus("reconnecting");
    const delay = Math.min(5_000, 500 * 2 ** (this.reconnectAttempts - 1));
    this.reconnectTimer = window.setTimeout(() => void this.connect(true), delay);
  }

  private flushPending(socket: WebSocket): void {
    const pending = this.pending;
    this.pending = [];
    this.pendingBytes = 0;
    for (const buffer of pending) this.sendAudio(socket, buffer);
  }

  private sendAudio(socket: WebSocket, buffer: ArrayBuffer): void {
    socket.send(
      JSON.stringify({
        realtimeInput: {
          audio: { data: base64(buffer), mimeType: "audio/pcm;rate=16000" },
        },
      }),
    );
  }

  private clearTimers(): void {
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
    if (this.rotationTimer) clearTimeout(this.rotationTimer);
    this.reconnectTimer = null;
    this.rotationTimer = null;
  }
}

function base64(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  for (let offset = 0; offset < bytes.length; offset += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000));
  }
  return btoa(binary);
}

export function liveWebsocketUrl(endpoint: string, ephemeralToken: string): string {
  const url = new URL(endpoint);
  // Raw Live WebSocket authenticates ephemeral credentials through
  // `access_token`; `key` is reserved for long-lived API keys.
  url.searchParams.set("access_token", ephemeralToken);
  return url.toString();
}

function normalize(value: string): string {
  return value.trim().replace(/\s+/g, " ").toLocaleLowerCase("vi-VN");
}

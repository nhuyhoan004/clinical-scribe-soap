"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import * as api from "@/lib/api";
import {
  EMPTY_TRANSCRIPT,
  GeminiLiveTranscriber,
  reduceTranscript,
  transcriptText,
  type GeminiLiveSession,
  type RealtimeStatus,
  type TranscriptAccumulator,
} from "@/lib/gemini-live";

type MimeChoice = { mime: string; extension: string };

const CANDIDATES: MimeChoice[] = [
  { mime: "audio/webm;codecs=opus", extension: ".webm" },
  { mime: "audio/webm", extension: ".webm" },
  { mime: "audio/mp4", extension: ".mp4" },
  { mime: "audio/ogg;codecs=opus", extension: ".ogg" },
];

const REALTIME_BATCH_BYTES = 3_200;
const SILENCE_FLUSH_MS = 700;
const SPEECH_RMS = 0.012;

function pickMimeType(): MimeChoice | null {
  if (typeof MediaRecorder === "undefined") return null;
  return CANDIDATES.find((candidate) => MediaRecorder.isTypeSupported(candidate.mime)) || null;
}

export type AudioRecorder = {
  supported: boolean;
  preparing: boolean;
  recording: boolean;
  finalizing: boolean;
  seconds: number;
  status: string;
  error: string | null;
  realtimeStatus: RealtimeStatus;
  realtimeText: string;
  toggle: () => void;
};

export type RealtimeSttContext = {
  encounterId?: string;
  encounterType?: string;
  /** Tên thuốc/triệu chứng ngắn do màn hình đã biết; backend vẫn lọc và cap. */
  medicalHints?: string[];
};

/**
 * MediaRecorder tạo file để chạy final STT. Cùng một MediaStream được rẽ sang
 * AudioWorklet để gửi PCM 16 kHz trực tiếp tới Gemini Live bằng ephemeral token.
 * MediaRecorder hoàn toàn độc lập và luôn tạo file cho final Gemini STT.
 */
export function useAudioRecorder(
  onRecorded: (file: File) => void,
  realtimeContext: RealtimeSttContext = {},
): AudioRecorder {
  const [supported] = useState(
    () =>
      typeof navigator !== "undefined" &&
      Boolean(navigator.mediaDevices?.getUserMedia) &&
      pickMimeType() !== null,
  );
  const [recording, setRecording] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const [finalizing, setFinalizing] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [status, setStatus] = useState(
    supported ? "" : "Trình duyệt này không ghi âm trực tiếp được. Dùng “Chọn tệp có sẵn” bên cạnh.",
  );
  const [error, setError] = useState<string | null>(null);
  const [realtimeStatus, setRealtimeStatus] = useState<AudioRecorder["realtimeStatus"]>("off");
  const [realtimeText, setRealtimeText] = useState("");

  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const onRecordedRef = useRef(onRecorded);
  const contextRef = useRef<AudioContext | null>(null);
  const workletRef = useRef<AudioWorkletNode | null>(null);
  const liveRef = useRef<GeminiLiveTranscriber | null>(null);
  const pcmChunksRef = useRef<ArrayBuffer[]>([]);
  const pcmBytesRef = useRef(0);
  const silenceMsRef = useRef(0);
  const speechSeenRef = useRef(false);
  const transcriptRef = useRef<TranscriptAccumulator>(EMPTY_TRANSCRIPT);
  const realtimeContextRef = useRef(realtimeContext);
  onRecordedRef.current = onRecorded;
  realtimeContextRef.current = realtimeContext;

  useEffect(() => {
    let interval: ReturnType<typeof setInterval> | null = null;
    if (recording) {
      setSeconds(0);
      interval = setInterval(() => setSeconds((prev) => prev + 1), 1000);
    } else {
      setSeconds(0);
    }
    return () => {
      if (interval) clearInterval(interval);
    };
  }, [recording]);

  const releaseStream = useCallback(() => {
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
  }, []);

  const sendBufferedPcm = useCallback(() => {
    if (pcmBytesRef.current === 0) return;
    const joined = new Uint8Array(pcmBytesRef.current);
    let offset = 0;
    for (const chunk of pcmChunksRef.current) {
      joined.set(new Uint8Array(chunk), offset);
      offset += chunk.byteLength;
    }
    pcmChunksRef.current = [];
    pcmBytesRef.current = 0;
    // Transport tự giữ queue có giới hạn khi đang reconnect. Không bao giờ để
    // backpressure của preview chặn MediaRecorder.
    liveRef.current?.sendPcm(joined.buffer);
  }, []);

  const stopRealtime = useCallback(() => {
    sendBufferedPcm();
    liveRef.current?.stop();
    liveRef.current = null;
    workletRef.current?.disconnect();
    workletRef.current = null;
    void contextRef.current?.close();
    contextRef.current = null;
    pcmChunksRef.current = [];
    pcmBytesRef.current = 0;
    silenceMsRef.current = 0;
    speechSeenRef.current = false;
    setRealtimeStatus("off");
  }, [sendBufferedPcm]);

  const startRealtime = useCallback(
    async (stream: MediaStream) => {
      if (!api.store.access || typeof AudioWorkletNode === "undefined") {
        setRealtimeStatus("unavailable");
        return;
      }
      setRealtimeText("");
      transcriptRef.current = EMPTY_TRANSCRIPT;
      setRealtimeStatus("connecting");
      try {
        const applyTranscript = (type: "interim" | "final", text: string) => {
          transcriptRef.current = reduceTranscript(transcriptRef.current, { type, text });
          setRealtimeText(transcriptText(transcriptRef.current));
        };
        const live = new GeminiLiveTranscriber({
          createSession: async () => {
            const context = realtimeContextRef.current;
            const response = await api.createRealtimeSttSession({
              encounter_id: context.encounterId,
              encounter_type: context.encounterType,
              medical_hints: context.medicalHints,
            });
            if (!response.ok) throw new Error("live_session_unavailable");
            const session = (await response.json()) as GeminiLiveSession;
            // Fail closed if a server deployment accidentally returns SMART.
            if (session.mode !== "VERBATIM") throw new Error("live_mode_not_verbatim");
            return session;
          },
          onStatus: setRealtimeStatus,
          onInterim: (text) => applyTranscript("interim", text),
          onFinal: (text) => applyTranscript("final", text),
        });
        liveRef.current = live;
        live.start();

        const context = new AudioContext();
        contextRef.current = context;
        await context.audioWorklet.addModule("/stt-pcm-worklet.js");
        const source = context.createMediaStreamSource(stream);
        const worklet = new AudioWorkletNode(context, "stt-pcm16-processor");
        const mute = context.createGain();
        mute.gain.value = 0;
        source.connect(worklet).connect(mute).connect(context.destination);
        workletRef.current = worklet;
        worklet.port.onmessage = (event: MessageEvent<ArrayBuffer>) => {
          const buffer = event.data;
          const pcm = new Int16Array(buffer);
          let energy = 0;
          for (const sample of pcm) energy += (sample / 32768) ** 2;
          const rms = pcm.length ? Math.sqrt(energy / pcm.length) : 0;
          const chunkMs = pcm.length / 16;
          if (rms >= SPEECH_RMS) {
            speechSeenRef.current = true;
            silenceMsRef.current = 0;
          } else if (speechSeenRef.current) {
            silenceMsRef.current += chunkMs;
          }
          pcmChunksRef.current.push(buffer);
          pcmBytesRef.current += buffer.byteLength;
          if (pcmBytesRef.current >= REALTIME_BATCH_BYTES) sendBufferedPcm();
          if (speechSeenRef.current && silenceMsRef.current >= SILENCE_FLUSH_MS) {
            sendBufferedPcm();
            liveRef.current?.endAudioStream();
            speechSeenRef.current = false;
            silenceMsRef.current = 0;
          }
        };
      } catch {
        stopRealtime();
        setRealtimeStatus("unavailable");
      }
    },
    [sendBufferedPcm, stopRealtime],
  );

  const stop = useCallback(() => {
    const recorder = recorderRef.current;
    if (recorder && recorder.state !== "inactive") {
      // MediaRecorder.stop() only REQUESTS finalization. The last dataavailable
      // event and onstop arrive asynchronously; consumers must not submit until
      // the File has actually been assembled in onstop.
      setFinalizing(true);
      recorder.stop();
    }
  }, []);

  const start = useCallback(async () => {
    const picked = pickMimeType();
    if (!picked) return;
    setPreparing(true);
    setFinalizing(false);
    setError(null);
    setStatus("Đang xin quyền micro…");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      streamRef.current = stream;
      const recorder = new MediaRecorder(stream, { mimeType: picked.mime });
      chunksRef.current = [];
      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) chunksRef.current.push(event.data);
      };
      recorder.onstop = () => {
        stopRealtime();
        releaseStream();
        recorderRef.current = null;
        setRecording(false);
        const blob = new Blob(chunksRef.current, { type: picked.mime });
        chunksRef.current = [];
        if (blob.size === 0) {
          setStatus("");
          setError("Không ghi được âm thanh nào — thử ghi lại và nói ít nhất 1-2 giây.");
          setFinalizing(false);
          return;
        }
        const stamp = new Date().toISOString().replace(/[:.]/g, "-");
        setStatus(`Đã ghi ${(blob.size / 1024).toFixed(0)} KB. Sẵn sàng chạy bản phiên âm chính xác.`);
        onRecordedRef.current(new File([blob], `ghi-am-${stamp}${picked.extension}`, { type: picked.mime }));
        setFinalizing(false);
      };
      recorder.onerror = () => {
        stopRealtime();
        releaseStream();
        recorderRef.current = null;
        setRecording(false);
        setFinalizing(false);
        setStatus("");
        setError("Lỗi khi ghi âm. Thử lại hoặc chọn tệp ghi âm có sẵn.");
      };
      recorderRef.current = recorder;
      recorder.start(250);
      setPreparing(false);
      setRecording(true);
      setStatus("Đang ghi âm… Bấm “Dừng ghi” khi xong.");
      void startRealtime(stream);
    } catch {
      setPreparing(false);
      setFinalizing(false);
      setStatus("");
      setError("Trình duyệt chặn micro. Cấp quyền micro cho trang này rồi thử lại.");
      releaseStream();
      setRecording(false);
    }
  }, [releaseStream, startRealtime, stopRealtime]);

  const toggle = useCallback(() => {
    if (recording) stop();
    else if (!preparing && !finalizing) void start();
  }, [finalizing, preparing, recording, start, stop]);

  useEffect(() => () => {
    recorderRef.current?.stop();
    stopRealtime();
    releaseStream();
  }, [releaseStream, stopRealtime]);

  return {
    supported,
    preparing,
    recording,
    finalizing,
    seconds,
    status,
    error,
    realtimeStatus,
    realtimeText,
    toggle,
  };
}

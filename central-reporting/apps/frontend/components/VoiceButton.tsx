"use client";

import { Square } from "lucide-react";
import { useEffect, useRef } from "react";
import { pushClientActivity } from "@/lib/activity-store";
import { useSelectedAssistantId } from "@/lib/assistant-state";
import { authFetch } from "@/lib/auth";
import { chatAsk } from "@/lib/chat-bridge";
import { InputTranscript, latestAssistantReply, speakableAnswer } from "@/lib/live-voice";
import { useAppConfig } from "@/lib/use-reporting-api";
import {
  appendAssistantPartial,
  appendUserPartial,
  finalizeTurn,
  getVoiceState,
  registerVoiceMute,
  registerVoiceStart,
  registerVoiceStop,
  resetVoice,
  setVoiceState,
  useVoiceState,
} from "@/lib/voice-state";

/**
 * Voice mode on GPT-Live with client delegation. The Live model handles the
 * spoken conversation; every substantive question is delegated here, asked
 * of the chat agent in the open ChatKit thread, and the agent's answer is
 * handed back as commentary for the Live model to speak.
 */

type VoiceButtonVariant = "header" | "composer";

// Trailing transcript fragments can land just after the delegation event.
const QUESTION_SETTLE_MS = 600;
const SLOW_ANSWER_MS = 12_000;
const SPEAKING_IDLE_MS = 1_500;
const CLOSE_TIMEOUT_MS = 1_500;

type DelegationJob = { ids: string[]; question: string };

export function VoiceButton({
  compact = false,
  variant = "header",
}: { compact?: boolean; variant?: VoiceButtonVariant } = {}) {
  const voice = useVoiceState();
  const appConfig = useAppConfig();
  const pcRef = useRef<RTCPeerConnection | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const dcRef = useRef<RTCDataChannel | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const acRef = useRef<AudioContext | null>(null);
  const rafRef = useRef<number | null>(null);
  const transcriptRef = useRef(new InputTranscript());
  const queueRef = useRef<Promise<void>>(Promise.resolve());
  const latestJobRef = useRef<DelegationJob | null>(null);
  const idleTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const closedRef = useRef<(() => void) | null>(null);

  const live = voice.status !== "idle" && voice.status !== "connecting";
  const connecting = voice.status === "connecting";
  const selectedAssistantId = useSelectedAssistantId();
  const assistantLabel = (appConfig.data?.assistants ?? []).find((a) => a.id === selectedAssistantId)?.label;

  // A Live session's instructions are fixed at start; an assistant switch is appended as context.
  const announcedAssistantRef = useRef<string | undefined>(undefined);
  useEffect(() => {
    const dc = dcRef.current;
    if (!live || !dc || dc.readyState !== "open" || !assistantLabel) return;
    if (announcedAssistantRef.current === undefined) {
      announcedAssistantRef.current = assistantLabel;
      return;
    }
    if (announcedAssistantRef.current === assistantLabel) return;
    announcedAssistantRef.current = assistantLabel;
    send({ type: "session.instructions.append", event_id: eventId("i"), delegation_id: null, content: `The user switched to the ${assistantLabel} assistant.` });
  }, [live, assistantLabel]);

  // Expose the persistent composer's controls to the voice overlay.
  useEffect(() => {
    const unregister = [registerVoiceStart(start), registerVoiceStop(() => void stop()), registerVoiceMute(setMuted)];
    return () => unregister.forEach((fn) => fn());
  });

  // Mic level drives both the composer waveform and voice overlay orb.
  useEffect(() => {
    if (voice.status === "idle" || !acRef.current) return;
    const analyser = (acRef.current as any).__analyser as AnalyserNode | undefined;
    if (!analyser) return;
    const buffer = new Uint8Array(analyser.frequencyBinCount);
    const tick = () => {
      if (getVoiceState().muted) {
        setVoiceState({ level: 0 });
        rafRef.current = requestAnimationFrame(tick);
        return;
      }
      analyser.getByteTimeDomainData(buffer);
      let sum = 0;
      for (let index = 0; index < buffer.length; index++) {
        const value = (buffer[index] - 128) / 128;
        sum += value * value;
      }
      setVoiceState({ level: Math.min(1, Math.sqrt(sum / buffer.length) * 3) });
      rafRef.current = requestAnimationFrame(tick);
    };
    rafRef.current = requestAnimationFrame(tick);
    return () => {
      if (rafRef.current) cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    };
  }, [voice.status]);

  async function start() {
    try {
      setVoiceState({ status: "connecting", error: null });
      transcriptRef.current = new InputTranscript();
      latestJobRef.current = null;
      announcedAssistantRef.current = undefined;

      const pc = new RTCPeerConnection();
      pcRef.current = pc;
      const audioEl = new Audio();
      audioEl.autoplay = true;
      audioRef.current = audioEl;
      pc.ontrack = (e) => { audioEl.srcObject = e.streams[0]; };

      const ms = await navigator.mediaDevices.getUserMedia({
        audio: { autoGainControl: true, echoCancellation: true, noiseSuppression: true },
      });
      streamRef.current = ms;
      ms.getTracks().forEach((track) => pc.addTrack(track, ms));

      try {
        const ac = new (window.AudioContext || (window as any).webkitAudioContext)();
        const src = ac.createMediaStreamSource(ms);
        const analyser = ac.createAnalyser();
        analyser.fftSize = 1024;
        src.connect(analyser);
        (ac as any).__analyser = analyser;
        acRef.current = ac;
      } catch { /* best effort */ }

      // The channel must exist before the offer so it is negotiated in the SDP.
      const dc = pc.createDataChannel("oai-events");
      dcRef.current = dc;
      dc.addEventListener("message", (msg) => onLiveEvent(msg.data));

      await pc.setLocalDescription(await pc.createOffer());
      await iceGatheringComplete(pc);
      const res = await authFetch("/api/voice/live-session", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sdp: pc.localDescription?.sdp, assistant_id: selectedAssistantId }),
      });
      if (!res.ok) {
        const detail = await res.json().then((body) => body?.detail).catch(() => null);
        throw new Error(typeof detail === "string" ? detail : `session ${res.status}`);
      }
      const answer = await res.json();
      await pc.setRemoteDescription({ type: "answer", sdp: answer.sdp });
    } catch (err) {
      const message = err instanceof Error ? `${err.name}: ${err.message}` : String(err);
      teardown();
      setVoiceState({ status: "idle", error: message });
      pushClientActivity({ kind: "info", name: "voice_session", text: `Voice mode unavailable: ${message}` });
    }
  }

  function onLiveEvent(raw: string) {
    let evt: any;
    try { evt = JSON.parse(raw); } catch { return; }
    switch (evt?.type) {
      case "session.started":
        setVoiceState({ status: "listening", muted: false, level: 0 });
        pushClientActivity({ kind: "info", name: "voice_session", text: "Voice mode connected" });
        return;
      case "session.input_transcript.delta": {
        const delta: string = evt.delta ?? "";
        if (!delta || getVoiceState().muted) return;
        transcriptRef.current.append(delta);
        if (getVoiceState().assistantPartial.trim()) finalizeTurn();
        appendUserPartial(delta);
        return;
      }
      case "session.output_transcript.delta": {
        const delta: string = evt.delta ?? "";
        if (!delta) return;
        appendAssistantPartial(delta);
        if (idleTimerRef.current) clearTimeout(idleTimerRef.current);
        idleTimerRef.current = setTimeout(() => {
          if (getVoiceState().status === "responding" && !latestJobRef.current) setVoiceState({ status: "listening" });
        }, SPEAKING_IDLE_MS);
        return;
      }
      case "session.delegation.created":
        void delegate(evt.delegation?.id);
        return;
      case "error":
        pushClientActivity({ kind: "info", name: "voice_error", text: `Voice error: ${evt.error?.message ?? "unknown"}` });
        return;
      case "session.closed":
        closedRef.current?.();
        teardown();
        return;
    }
  }

  async function delegate(id: string | undefined) {
    if (!id) return;
    setVoiceState({ status: "thinking" });
    await sleep(QUESTION_SETTLE_MS);
    const question = transcriptRef.current.take();
    if (!question) {
      // A second delegation for a question already being answered joins that answer.
      if (latestJobRef.current) latestJobRef.current.ids.push(id);
      else commentary([id], "I didn't catch the question. Could you say it again?");
      return;
    }
    const job: DelegationJob = { ids: [id], question };
    latestJobRef.current = job;
    queueRef.current = queueRef.current.then(() => answer(job));
  }

  async function answer(job: DelegationJob) {
    pushClientActivity({ kind: "info", name: "voice_delegation", text: `Asking the chat agent: ${job.question.slice(0, 80)}` });
    const slow = setTimeout(() => commentary(job.ids, "Still working on it."), SLOW_ANSWER_MS);
    try {
      const threadId = await chatAsk(job.question);
      const reply = threadId ? await latestReply(threadId) : "";
      commentary(job.ids, speakableAnswer(reply) || "The chat agent finished without a written answer. Anything it produced is on screen.");
    } catch (err) {
      const reason = err instanceof Error ? err.message : String(err);
      commentary(job.ids, `I couldn't get that answer because ${reason}.`);
    } finally {
      clearTimeout(slow);
      if (latestJobRef.current === job) latestJobRef.current = null;
    }
  }

  /** Speak once, on the newest delegation that is waiting for this answer. */
  function commentary(ids: string[], content: string) {
    const id = ids[ids.length - 1];
    if (id) send({ type: "session.commentary.append", event_id: eventId("c"), delegation_id: id, content });
  }

  function send(event: Record<string, unknown>) {
    const dc = dcRef.current;
    if (!dc || dc.readyState !== "open") return;
    try { dc.send(JSON.stringify(event)); } catch { /* channel closing */ }
  }

  async function stop() {
    const dc = dcRef.current;
    if (dc?.readyState === "open") {
      const closed = new Promise<void>((resolve) => { closedRef.current = resolve; });
      send({ type: "session.close", event_id: eventId("x") });
      await Promise.race([closed, sleep(CLOSE_TIMEOUT_MS)]);
    }
    teardown();
  }

  function teardown() {
    closedRef.current = null;
    if (idleTimerRef.current) clearTimeout(idleTimerRef.current);
    idleTimerRef.current = null;
    try { dcRef.current?.close(); } catch { /* ignore */ }
    try { pcRef.current?.close(); } catch { /* ignore */ }
    streamRef.current?.getTracks().forEach((t) => t.stop());
    if (audioRef.current) audioRef.current.srcObject = null;
    try { acRef.current?.close(); } catch { /* ignore */ }
    pcRef.current = null;
    streamRef.current = null;
    dcRef.current = null;
    audioRef.current = null;
    acRef.current = null;
    latestJobRef.current = null;
    resetVoice();
  }

  function setMuted(muted: boolean) {
    streamRef.current?.getAudioTracks().forEach((track) => {
      track.enabled = !muted;
    });
    send({ type: muted ? "session.input_audio.mute" : "session.input_audio.unmute", event_id: eventId("m") });
    if (muted) {
      const current = getVoiceState();
      setVoiceState({
        muted: true,
        level: 0,
        userPartial: "",
        status: current.status === "user-speaking" ? "listening" : current.status,
      });
      pushClientActivity({ kind: "info", name: "voice_mute", text: "Voice mic muted" });
      return;
    }
    setVoiceState({ muted: false });
    pushClientActivity({ kind: "info", name: "voice_mute", text: "Voice mic unmuted" });
  }

  const label = connecting ? "Connecting" : live ? "Listening" : "Voice";

  const isComposer = variant === "composer";
  const showLabel = isComposer ? live : !compact || live;
  const composerTone = live
    ? "border-[var(--coral)]/40 text-[var(--coral)] bg-[var(--coral)]/10"
    : connecting
    ? "border-[var(--line-hi)] text-[var(--muted-hi)] bg-[var(--surface)]/95"
    : "border-transparent text-[var(--muted-hi)] hover:text-[var(--bone)] hover:bg-[var(--surface-hi)]";
  const headerTone = live
    ? "border-[var(--coral)]/50 text-[var(--coral)] bg-[var(--coral)]/10"
    : connecting
    ? "border-[var(--line-hi)] text-[var(--muted-hi)]"
    : "border-[var(--line-hi)] text-[var(--muted-hi)] hover:text-[var(--bone)] hover:border-[var(--bone-soft)]";

  return (
    <button
      onClick={live || connecting ? () => void stop() : start}
      className={`pointer-events-auto relative flex items-center font-mono uppercase rounded-full border transition-all ${
        isComposer
          ? showLabel
            ? "h-7 gap-1.5 px-2.5 text-[9px] tracking-[0.1em]"
            : "h-8 w-8 justify-center text-[9px] tracking-[0.1em]"
          : showLabel
          ? "gap-1.5 px-2.5 py-1 text-[10.5px] tracking-[0.18em]"
          : "gap-1.5 p-1.5 text-[10.5px] tracking-[0.18em]"
      } ${isComposer ? composerTone : headerTone}`}
      title={live ? "Stop voice mode" : "Start voice mode"}
      aria-label={live ? "Stop voice mode" : "Start voice mode"}
    >
      {live ? <Square size={11} /> : <VoiceGlyph compact={!showLabel} />}
      {live ? <WaveBars level={voice.level} /> : showLabel ? <span>{label}</span> : null}
    </button>
  );
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

async function latestReply(threadId: string): Promise<string> {
  const res = await authFetch("/chatkit", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ type: "items.list", params: { thread_id: threadId, limit: 20, order: "desc" } }),
  });
  if (!res.ok) throw new Error(`the chat thread could not be read (${res.status})`);
  const page = await res.json();
  return latestAssistantReply(Array.isArray(page?.data) ? page.data : []);
}

/** The offer is posted once, so wait for every ICE candidate to be in it. */
function iceGatheringComplete(pc: RTCPeerConnection, timeoutMs = 5_000): Promise<void> {
  if (pc.iceGatheringState === "complete") return Promise.resolve();
  return new Promise((resolve) => {
    const done = () => {
      if (pc.iceGatheringState !== "complete") return;
      pc.removeEventListener("icegatheringstatechange", done);
      resolve();
    };
    pc.addEventListener("icegatheringstatechange", done);
    setTimeout(resolve, timeoutMs);
  });
}

function eventId(prefix: string): string {
  return `${prefix}_${Math.random().toString(36).slice(2, 12)}`;
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** Five reactive bars next to the Stop icon — height tracks mic RMS. */
function WaveBars({ level }: Readonly<{ level: number }>) {
  const base = 0.25 + level * 0.85;
  const bars = [base, base * 1.2, base * 0.8, base * 1.4, base * 0.6];
  return (
    <span className="flex items-end gap-[2px] h-[12px]" aria-hidden>
      {bars.map((h, i) => (
        <span
          key={i}
          className="block w-[2px] rounded-[1px] bg-[var(--coral)]"
          style={{
            height: `${Math.min(100, h * 100)}%`,
            transition: "height 80ms linear",
          }}
        />
      ))}
    </span>
  );
}

function VoiceGlyph({ compact }: Readonly<{ compact: boolean }>) {
  const bars = compact ? [7, 13, 16, 10] : [8, 15, 18, 12, 9];
  const width = compact ? 18 : 23;
  return (
    <svg
      aria-hidden
      width={width}
      height="18"
      viewBox={`0 0 ${width} 18`}
      fill="none"
      className="shrink-0"
    >
      {bars.map((height, index) => {
        const x = index * 5 + 1;
        return (
          <rect
            key={`${height}-${index}`}
            x={x}
            y={(18 - height) / 2}
            width="3"
            height={height}
            rx="1.5"
            fill="currentColor"
          />
        );
      })}
    </svg>
  );
}

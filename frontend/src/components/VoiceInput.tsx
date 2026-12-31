import { languageName, t } from "../i18n";
import { isTelegram } from "../telegram";
import { useCallback, useEffect, useRef, useState } from "react";
import { LoaderCircle, Mic, Square, Upload, X } from "lucide-react";
import { api } from "../api";
import { errorText } from "../utils";

type SpeechConfig = {
  enabled: boolean;
  model: string;
  max_bytes: number;
  max_seconds: number;
  expected_language?: string | null;
  language_hint?: string;
};
type Transcript = {
  text: string;
  language: string;
  duration_seconds: number;
  expected_language?: string | null;
  language_mismatch?: boolean;
};
type Phase = "idle" | "requesting" | "recording" | "transcribing";
const HARD_MAX_BYTES = 8 * 1024 * 1024;
const HARD_MAX_SECONDS = 120;

function audioType(file: File) {
  if (file.type.startsWith("audio/")) return file.type;
  const extension = file.name.split(".").at(-1)?.toLowerCase();
  return (
    {
      wav: "audio/wav",
      mp3: "audio/mpeg",
      m4a: "audio/mp4",
      mp4: "audio/mp4",
      ogg: "audio/ogg",
      webm: "audio/webm",
      flac: "audio/flac",
    }[extension || ""] || ""
  );
}

export function VoiceInput({
  enabled,
  open,
  disabled,
  onBusyChange,
  onTranscript,
}: {
  enabled: boolean;
  open: boolean;
  disabled: boolean;
  onBusyChange: (busy: boolean) => void;
  onTranscript: (text: string) => string | null;
}) {
  const [config, setConfig] = useState<SpeechConfig | null>(null);
  const [configError, setConfigError] = useState(false);
  const [configAttempt, setConfigAttempt] = useState(0);
  const [phase, setPhase] = useState<Phase>("idle");
  const [seconds, setSeconds] = useState(0);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const phaseRef = useRef<Phase>("idle");
  const generation = useRef(0);
  const mounted = useRef(false);
  const media = useRef<MediaStream | null>(null);
  const recorder = useRef<MediaRecorder | null>(null);
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);
  const abort = useRef<AbortController | null>(null);
  const fileInput = useRef<HTMLInputElement | null>(null);
  const callbacks = useRef({ onBusyChange, onTranscript });
  callbacks.current = { onBusyChange, onTranscript };
  const maxBytes = Math.min(
    config?.max_bytes || HARD_MAX_BYTES,
    HARD_MAX_BYTES,
  );
  const maxSeconds = Math.min(
    config?.max_seconds || HARD_MAX_SECONDS,
    HARD_MAX_SECONDS,
  );
  const canRecord =
    window.isSecureContext &&
    typeof MediaRecorder !== "undefined" &&
    Boolean(navigator.mediaDevices?.getUserMedia);

  const changePhase = useCallback((next: Phase) => {
    phaseRef.current = next;
    if (mounted.current) setPhase(next);
    callbacks.current.onBusyChange(next !== "idle");
  }, []);
  const releaseMedia = useCallback(() => {
    if (timer.current) clearInterval(timer.current);
    timer.current = null;
    media.current?.getTracks().forEach((track) => track.stop());
    media.current = null;
  }, []);
  const cancel = useCallback(() => {
    generation.current += 1;
    abort.current?.abort();
    abort.current = null;
    const active = recorder.current;
    recorder.current = null;
    if (active && active.state !== "inactive") active.stop();
    releaseMedia();
    changePhase("idle");
  }, [changePhase, releaseMedia]);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      cancel();
    };
  }, [cancel]);
  useEffect(() => {
    const controller = new AbortController();
    setConfigError(false);
    void api<SpeechConfig>("/agent/speech", undefined, controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) setConfig(result);
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setConfig(null);
          setConfigError(true);
        }
      });
    return () => controller.abort();
  }, [configAttempt]);
  useEffect(() => {
    if (!open || !enabled) cancel();
  }, [open, enabled, cancel]);

  const transcribe = async (audio: Blob, epoch: number) => {
    if (!mounted.current || epoch !== generation.current) return;
    releaseMedia();
    if (!audio.size || audio.size > maxBytes) {
      setError(
        audio.size
          ? t(
              "voiceinput.audio_must_be_smaller_than_value_mb_try_a_shorter_recordin",
              { value1: Math.floor(maxBytes / 1024 / 1024) },
            )
          : t("voiceinput.no_audio_was_recorded_please_try_again"),
      );
      changePhase("idle");
      return;
    }
    changePhase("transcribing");
    const controller = new AbortController();
    abort.current = controller;
    try {
      const result = await api<Transcript>(
        "/agent/transcribe",
        audio,
        controller.signal,
      );
      if (!mounted.current || epoch !== generation.current) return;
      if (
        !Number.isFinite(result.duration_seconds) ||
        result.duration_seconds > maxSeconds
      )
        throw new Error(
          t(
            "voiceinput.audio_must_be_value_seconds_or_shorter_choose_a_shorter_cl",
            { value1: maxSeconds },
          ),
        );
      const text = result.text.trim();
      if (!text)
        throw new Error(
          t("voiceinput.no_speech_was_detected_try_again_in_a_quieter_place"),
        );
      const appendError = callbacks.current.onTranscript(text);
      if (appendError) throw new Error(appendError);
      setMessage(
        result.language_mismatch && result.expected_language
          ? t("voice.languageMismatch", {
              detected: languageName(result.language),
              expected: languageName(result.expected_language),
            })
          : t(
              "voiceinput.speech_added_to_your_draft_review_it_then_send_to_ask_the_",
            ),
      );
    } catch (e) {
      if (
        mounted.current &&
        epoch === generation.current &&
        !controller.signal.aborted
      )
        setError(errorText(e));
    } finally {
      if (mounted.current && epoch === generation.current) {
        abort.current = null;
        changePhase("idle");
      }
    }
  };
  const stopRecording = () => {
    if (recorder.current?.state === "recording") {
      recorder.current.stop();
      releaseMedia();
    }
  };
  const startRecording = async () => {
    if (
      !config?.enabled ||
      !enabled ||
      disabled ||
      phaseRef.current !== "idle" ||
      !canRecord
    )
      return;
    const epoch = ++generation.current;
    setError("");
    setMessage("");
    setSeconds(0);
    changePhase("requesting");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!mounted.current || epoch !== generation.current) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      media.current = stream;
      const mime = [
        "audio/webm;codecs=opus",
        "audio/mp4",
        "audio/ogg;codecs=opus",
      ].find((type) => MediaRecorder.isTypeSupported(type));
      const active = new MediaRecorder(
        stream,
        mime ? { mimeType: mime, audioBitsPerSecond: 64000 } : undefined,
      );
      recorder.current = active;
      const chunks: Blob[] = [];
      let bytes = 0;
      active.ondataavailable = (event) => {
        if (!mounted.current || epoch !== generation.current) return;
        bytes += event.data.size;
        if (bytes > maxBytes) {
          cancel();
          setError(
            t(
              "voiceinput.the_recording_reached_the_audio_size_limit_record_a_shorte",
            ),
          );
          return;
        }
        if (event.data.size) chunks.push(event.data);
      };
      active.onerror = () => {
        if (epoch === generation.current) {
          cancel();
          setError(
            t(
              "voiceinput.recording_stopped_unexpectedly_try_again_or_upload_an_audi",
            ),
          );
        }
      };
      active.onstop = () => {
        if (epoch !== generation.current || !mounted.current) return;
        recorder.current = null;
        void transcribe(
          new Blob(chunks, { type: active.mimeType || "audio/webm" }),
          epoch,
        );
      };
      active.start(250);
      changePhase("recording");
      const started = Date.now();
      timer.current = setInterval(() => {
        if (!mounted.current || epoch !== generation.current) return;
        const elapsedMilliseconds = Date.now() - started;
        const elapsed = Math.floor(elapsedMilliseconds / 1000);
        setSeconds(Math.min(elapsed, maxSeconds));
        if (
          elapsedMilliseconds >= maxSeconds * 1000 - 500 &&
          active.state === "recording"
        ) {
          active.stop();
          releaseMedia();
        }
      }, 250);
    } catch (e) {
      if (!mounted.current || epoch !== generation.current) return;
      releaseMedia();
      changePhase("idle");
      const name = e instanceof DOMException ? e.name : "";
      setError(
        name === "NotAllowedError"
          ? t(
              "voiceinput.microphone_access_was_not_granted_allow_it_in_your_browser",
            )
          : name === "NotFoundError"
            ? t(
                "voiceinput.no_microphone_was_found_you_can_upload_an_audio_file_inste",
              )
            : t(
                "voiceinput.the_microphone_could_not_start_try_again_or_upload_an_audi",
              ),
      );
    }
  };
  const upload = (file: File | undefined) => {
    if (
      !file ||
      !config?.enabled ||
      !enabled ||
      disabled ||
      phaseRef.current !== "idle"
    )
      return;
    setError("");
    setMessage("");
    const type = audioType(file);
    if (!type) {
      setError(
        t(
          "voiceinput.choose_an_audio_file_such_as_wav_mp3_m4a_webm_ogg_or_flac",
        ),
      );
      return;
    }
    const epoch = ++generation.current;
    void transcribe(file.slice(0, file.size, type), epoch);
  };
  const active = phase !== "idle";
  return (
    <div className="voice-input">
      <input
        ref={fileInput}
        className="sr-only"
        type="file"
        accept="audio/*,.wav,.mp3,.m4a,.mp4,.webm,.ogg,.flac"
        aria-label={t("voiceinput.upload_voice_message_audio")}
        disabled={!config?.enabled || !enabled || disabled || active}
        onChange={(event) => {
          const file = event.target.files?.[0];
          event.target.value = "";
          upload(file);
        }}
      />
      <div className="voice-controls">
        {phase === "recording" ? (
          <button
            type="button"
            className="voice-action recording"
            onClick={stopRecording}
          >
            <Square size={13} />
            {t("voiceinput.stop_transcribe")}
          </button>
        ) : (
          <button
            type="button"
            className="voice-action"
            disabled={
              !config?.enabled || !enabled || disabled || active || !canRecord
            }
            onClick={() => void startRecording()}
          >
            <Mic size={15} />
            {t("voiceinput.record")}
          </button>
        )}
        <button
          type="button"
          className="voice-action"
          disabled={!config?.enabled || !enabled || disabled || active}
          onClick={() => fileInput.current?.click()}
        >
          <Upload size={15} />
          {t("voiceinput.upload_audio")}
        </button>
        {active && (
          <button
            type="button"
            className="voice-cancel"
            aria-label={t("voiceinput.cancel_voice_input")}
            onClick={cancel}
          >
            <X size={15} />
          </button>
        )}
      </div>
      {active && (
        <div className="voice-status" role="status">
          {phase === "recording" ? (
            <>
              <span className="recording-dot" />
              {t("voiceinput.recording")} {seconds}
              {t("voiceinput.s")} {maxSeconds}
              {t("voiceinput.s_2")}
            </>
          ) : (
            <>
              <LoaderCircle size={13} className="voice-spinner" />
              {phase === "requesting"
                ? t("voiceinput.waiting_for_microphone_permission")
                : t("voiceinput.transcribing_on_your_household_server")}
            </>
          )}
        </div>
      )}
      {!active && (
        <p className="voice-help">
          {configError ? (
            <>
              {t("voiceinput.voice_connection_unavailable")}{" "}
              <button
                type="button"
                onClick={() => setConfigAttempt((n) => n + 1)}
              >
                {t("voiceinput.retry")}
              </button>
            </>
          ) : !config ? (
            t("voiceinput.checking_voice_availability")
          ) : !config.enabled ? (
            t(
              "voiceinput.voice_is_not_enabled_on_this_installation_you_can_still_ty",
            )
          ) : !enabled ? (
            t("voiceinput.select_an_assistant_in_connections_to_use_voice")
          ) : !canRecord ? (
            t(
              "voiceinput.microphone_recording_needs_https_or_localhost_in_a_support",
              {
                value1: maxSeconds,
                value2: Math.floor(maxBytes / 1024 / 1024),
              },
            )
          ) : (
            t(
              "voiceinput.record_or_upload_up_to_values_value_mb_review_the_text_the",
              {
                value1: maxSeconds,
                value2: Math.floor(maxBytes / 1024 / 1024),
              },
            )
          )}
        </p>
      )}
      {error && (
        <p className="voice-error" role="alert">
          {error}
        </p>
      )}
      {message && (
        <p className="voice-result" role="status">
          {message}
        </p>
      )}
      {isTelegram() && (
        <p className="voice-help">{t("telegram.voice_bot_hint")}</p>
      )}
    </div>
  );
}

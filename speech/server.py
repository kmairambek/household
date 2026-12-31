"""Internal CPU speech service; no accounts, database access or audio retention."""

import io
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_BYTES = 8 * 1024 * 1024
MAX_SECONDS = 120
SAMPLE_RATE = 16000
MAX_TEXT = 4000
MODEL = None
GATE = threading.BoundedSemaphore(1)


def decode_clip(data):
    import av
    import numpy as np

    chunks, count = [], 0
    resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
    # Only an in-memory file is supplied. A format allowlist excludes playlists
    # and network-backed demuxers, including nested HLS media URLs.
    with av.open(
        io.BytesIO(data),
        mode="r",
        options={
            "format_whitelist": "wav,mp3,mov,matroska,webm,ogg,aac,flac",
            "protocol_whitelist": "",
        },
    ) as container:
        if not container.streams.audio:
            raise ValueError("No audio stream")
        if container.duration and container.duration / av.time_base > MAX_SECONDS + 1:
            raise ValueError("Audio exceeds duration limit")
        for frame in container.decode(audio=0):
            frame.pts = None
            for converted in resampler.resample(frame):
                chunk = converted.to_ndarray().flatten()
                count += chunk.size
                if count > MAX_SECONDS * SAMPLE_RATE:
                    raise ValueError("Audio exceeds duration limit")
                chunks.append(chunk)
        for converted in resampler.resample(None):
            chunk = converted.to_ndarray().flatten()
            count += chunk.size
            if count > MAX_SECONDS * SAMPLE_RATE:
                raise ValueError("Audio exceeds duration limit")
            chunks.append(chunk)
    if count < SAMPLE_RATE // 4:
        raise ValueError("Audio is too short")
    return np.concatenate(chunks).astype(np.float32) / 32768.0


def transcribe(data, language=None):
    audio = decode_clip(data)
    segments, info = MODEL.transcribe(
        audio,
        beam_size=3,
        vad_filter=True,
        condition_on_previous_text=False,
        temperature=0,
        language=language,
    )
    text = ""
    for segment in segments:
        text += segment.text
        if len(text) > MAX_TEXT:
            raise ValueError("Transcript is too long")
    if not text.strip():
        raise ValueError("No speech found")
    return {
        "text": text.strip(),
        "language": info.language,
        "duration_seconds": round(len(audio) / SAMPLE_RATE, 3),
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, value):
        data = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.reply(200 if self.path == "/health" and MODEL is not None else 503, {"ready": MODEL is not None})

    def do_POST(self):
        if self.path != "/transcribe":
            self.reply(404, {"error": "not_found"})
            return
        if MODEL is None:
            self.reply(503, {"error": "starting"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if not 0 < length <= MAX_BYTES or self.headers.get("Transfer-Encoding"):
            self.reply(413, {"error": "audio_size"})
            return
        if not GATE.acquire(blocking=False):
            self.reply(429, {"error": "busy"})
            return
        # The only inference slot has a hard watchdog, including media decoding.
        # A wedged native decoder/model exits this isolated service; Docker
        # restarts it. No household data or other inference job is in this process.
        watchdog = threading.Timer(150, lambda: os._exit(70))
        watchdog.daemon = True
        watchdog.start()
        try:
            self.connection.settimeout(10)
            data = self.rfile.read(length)
            if len(data) != length:
                raise ValueError("Incomplete audio")
            language = self.headers.get("X-Speech-Language")
            if language is not None:
                from faster_whisper.tokenizer import _LANGUAGE_CODES

                if language not in _LANGUAGE_CODES:
                    raise ValueError("Unsupported language")
            result = transcribe(data, language=language)
            self.reply(200, result)
        except (BrokenPipeError, ConnectionError, TimeoutError):
            pass
        except Exception:
            # Neither raw audio nor transcripts/provider errors go into logs.
            self.reply(422, {"error": "invalid_or_empty_audio"})
        finally:
            watchdog.cancel()
            GATE.release()


def load_model():
    from faster_whisper import WhisperModel

    global MODEL
    name = os.environ.get("SPEECH_MODEL", "base")
    if name not in ("tiny", "base", "small", "tiny.en", "base.en", "small.en"):
        raise ValueError("Select tiny, base, small or their .en variants for the bounded CPU service")
    params = dict(device="cpu", compute_type="int8", cpu_threads=2, num_workers=1, download_root="/models")
    try:
        MODEL = WhisperModel(name, local_files_only=True, **params)
    except (ValueError, FileNotFoundError):
        MODEL = WhisperModel(name, **params)
    print("Local speech model ready", flush=True)


if __name__ == "__main__":
    # Serve readiness while the first-start model download runs.
    def initialize():
        try:
            load_model()
        except Exception as error:
            reason = type(error).__name__
            print(f"The speech model could not be downloaded or loaded ({reason}). Trying again.", flush=True)
            os._exit(71)

    threading.Thread(target=initialize, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 8091), Handler).serve_forever()

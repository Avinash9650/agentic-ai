import argparse
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time

import sheets_sync
from gemini_provider import ask_gemini, ask_gemini_audio, GeminiTemporaryError

ROOT = Path(__file__).resolve().parent
from dotenv import load_dotenv
load_dotenv(ROOT / ".env")
STORE = ROOT / "storage"
TRANSCRIPTS = {"txt", "srt", "vtt"}
RETENTION = 24 * 60 * 60


def connect():
    db = sqlite3.connect(STORE / "audit.sqlite", timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    return db


def cleanup():
    while True:
        try:
            cutoff = time.time() - RETENTION
            # Scan unregistered sources too, including a crash during upload.
            for path in [*STORE.glob("*.source"), *STORE.glob("*.upload")]:
                try:
                    if path.stat().st_mtime <= cutoff:
                        path.unlink()
                except FileNotFoundError:
                    pass
                except OSError:
                    print("Source cleanup will retry.", flush=True)
        except OSError:
            print("Storage cleanup will retry.", flush=True)
        time.sleep(5)


def redact(value):
    # Preserve normal quoted prices. Remove long digit sequences and labeled security codes.
    value = re.sub(r"(?<!\d)(?:\d[\s.-]*){12,19}(?!\d)", "[redacted] ", value)
    value = re.sub(
        r"(?i)\b(cvv2?|cvc2?|security code|card verification code)\s*"
        r"(?:is\s*|[:#=]\s*)?(?:\d[ -]*){3,4}\b",
        r"\1 [redacted]", value,
    )
    return value


def source_lines(path, kind):
    marker = ""
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if "-->" in line and re.match(r"^\d[\d:. ,]+-->", line):
            marker = line.split("-->", 1)[0].strip() + " "
            continue
        if not line or (kind != "txt" and (line.isdigit() or line == "WEBVTT")):
            continue
        yield marker + redact(line)


def recording_duration(path):
    try:
        import av
        with av.open(str(path), mode="r") as container:
            audio = next(iter(container.streams.audio), None)
            if audio is None:
                return None
            if audio.duration is not None and audio.time_base is not None:
                return max(0, round(audio.duration * audio.time_base))
            if container.duration is not None:
                return max(0, round(container.duration / av.time_base))
    except Exception as exc:
        print(f"Recording duration unavailable ({type(exc).__name__}).", flush=True)
    return None


def process(db, job, sync_enabled=False):
    job_id = job["id"]
    path = STORE / (job_id + ".source")
    is_transcript = job["kind"] in TRANSCRIPTS

    def check_deadline():
        if time.time() >= job["created"] + RETENTION:
            raise RuntimeError("The source expired before analysis finished. Upload it again.")

    preserve = False
    try:
        check_deadline()
        if not path.is_file():
            raise RuntimeError("The source file is missing. Upload it again.")
        db.execute("UPDATE calls SET status='Analyzing', error=NULL WHERE id=?", (job_id,))
        duration = None if is_transcript else recording_duration(path)
        check_deadline()
        if is_transcript:
            lines = []
            for line in source_lines(path, job["kind"]):
                check_deadline()
                lines.append(line)
            if not lines:
                raise RuntimeError("Empty transcript.")
            data = ask_gemini(sheets_sync.GEMINI_PROMPT, {"transcript": "\n".join(lines)},
                              sheets_sync.GEMINI_SCHEMA, check_deadline=check_deadline)
        else:
            data = ask_gemini_audio(sheets_sync.GEMINI_AUDIO_PROMPT, path,
                                    sheets_sync.GEMINI_SCHEMA, check_deadline=check_deadline)
        report = sheets_sync.gemini_report(data)
        sheets_sync.log_classification("gemini-final", {"keyword": report["tfn"]["keyword"], "call_potential": report["call_potential"]})
        check_deadline()
        report["generated_at"] = int(time.time())
        report["duration_seconds"] = duration
        db.execute("BEGIN IMMEDIATE")
        try:
            db.execute("UPDATE calls SET status='Report Ready', report=? WHERE id=?",
                       (json.dumps(report, ensure_ascii=False), job_id))
            if sync_enabled:
                db.execute("INSERT OR IGNORE INTO sheets_outbox(call_id) VALUES (?)", (job_id,))
            db.commit()
        except Exception:
            db.rollback()
            raise
    except GeminiTemporaryError as exc:
        preserve = True
        db.execute("UPDATE calls SET status='Queued', error=? WHERE id=?", (str(exc), job_id))
        print(f"Gemini temporarily unavailable; queue paused for 300 seconds. Job {job_id} retained within retention window.", flush=True)
        return 300
    except Exception as exc:
        message = str(exc) if isinstance(exc, RuntimeError) else (
            "Could not read or process this source. Check the file and worker dependencies."
        )
        db.execute("UPDATE calls SET status='Failed', error=? WHERE id=?", (message, job_id))
        print(f"Job {job_id} failed ({type(exc).__name__}).", flush=True)
    finally:
        try:
            if not preserve:
                path.unlink(missing_ok=True)
        except OSError:
            print("Source cleanup will retry.", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true", help="Process at most one queued job.")
    args = parser.parse_args()
    if os.getenv("AUDITIQ_PROVIDER", "gemini").strip().lower() != "gemini":
        raise SystemExit("Set AUDITIQ_PROVIDER=gemini in .env and current terminal.")
    if os.getenv("AUDITIQ_CLOUD_APPROVED_INPUTS", "").lower() != "yes":
        raise SystemExit("Gemini disabled: only approved non-confidential, anonymized inputs may be queued. See README.")
    if not os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GEMINI_API_KEY", "").startswith("YOUR_"):
        raise SystemExit("Set GEMINI_API_KEY in .env")
    if os.getenv("AUDITIQ_AUDIO_APPROVED_INPUTS", "").lower() != "yes":
        raise SystemExit("Direct audio disabled: queue only approved anonymized, non-confidential audio and transcripts. See README.")
    STORE.mkdir(mode=0o700, exist_ok=True)
    db = connect()
    db.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
    # Run one worker instance per app. Resume interrupted jobs when their source is still present.
    db.execute("UPDATE calls SET status='Queued' WHERE status IN ('Analyzing','Transcribing')")
    threading.Thread(target=cleanup, daemon=True).start()
    print(f"Sales call worker running with Gemini direct audio; model {os.getenv('AUDITIQ_GEMINI_MODEL', 'gemini-3.8-flash') }.", flush=True)
    key_file = os.getenv("AUDITIQ_SHEETS_KEY")
    sync = sheets_sync.SheetsSync(key_file) if key_file else None
    if sync:
        sheets_sync.prepare(db)
        print("Google Sheets sync enabled.", flush=True)
    while True:
        job = db.execute("SELECT * FROM calls WHERE status='Queued' ORDER BY created LIMIT 1").fetchone()
        pause = 0
        if job:
            pause = process(db, job, sync_enabled=sync is not None) or 0
        if sync:
            sync.send_next(db)
        if args.once:
            break
        if pause:
            time.sleep(pause)
        elif not job:
            time.sleep(2)


if __name__ == "__main__":
    main()

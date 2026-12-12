"""Import RingEX call recordings into the local AuditIQ worker queue."""
import argparse
import base64
import getpass
import json
import os
import sqlite3
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

ROOT = Path(__file__).resolve().parent
PLATFORM = "https://platform.ringcentral.com"
LIMIT = 512 * 1024 * 1024


def trusted(url):
    parts = urlsplit(url)
    if (parts.scheme != "https" or not (parts.hostname or "").endswith(".ringcentral.com")
            or parts.username or parts.password or parts.port not in (None, 443)):
        raise ValueError("Unexpected RingCentral URL")
    return url


class RingRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, trusted(newurl))


http = build_opener(RingRedirect())


def request_at(stage, request, timeout):
    try:
        return http.open(request, timeout=timeout)
    except HTTPError as error:
        error.stage = stage
        error.msg = f"{stage}: {error.msg}"
        raise


class Client:
    def __init__(self):
        client = os.getenv("RC_CLIENT_ID") or input("RingCentral Client ID: ").strip()
        secret = os.getenv("RC_CLIENT_SECRET") or getpass.getpass("Client secret (hidden): ")
        self.jwt = os.getenv("RC_JWT") or getpass.getpass("User JWT (hidden): ")
        self.basic = base64.b64encode(f"{client}:{secret}".encode()).decode()
        self.until = 0

    def authenticate(self):
        if time.time() >= self.until:
            data = urlencode(dict(grant_type="urn:ietf:params:oauth:grant-type:jwt-bearer",
                                  assertion=self.jwt)).encode()
            request = Request(PLATFORM + "/restapi/oauth/token", data=data,
                              headers={"Authorization": "Basic " + self.basic})
            with request_at("JWT login", request, 60) as response:
                result = json.load(response)
            self.token = result["access_token"]
            self.until = time.time() + max(1, int(result["expires_in"]) - 60)

    def get(self, url, stage):
        self.authenticate()
        request = Request(trusted(url), headers={"Authorization": "Bearer " + self.token})
        return request_at(stage, request, 90)


def iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


def records(client, start, end):
    query = urlencode(dict(recordingType="All", dateFrom=iso(start), dateTo=iso(end), perPage=100))
    url = PLATFORM + "/restapi/v1.0/account/~/call-log?" + query
    while url:
        with client.get(url, "Call Log") as response:
            page = json.load(response)
        yield from page["records"]
        url = page.get("navigation", {}).get("nextPage", {}).get("uri")


def matches_tfn(call, tfn):
    if not tfn:
        return True
    number = str((call.get("to") or {}).get("phoneNumber") or "")
    digits = "".join(ch for ch in number if ch in "0123456789")
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits == tfn


def call_start(call):
    try:
        return int(datetime.fromisoformat(call["startTime"].replace("Z", "+00:00")).timestamp())
    except (KeyError, ValueError, AttributeError):
        return None


def enqueue(db, store, client, call, task_id=None, replay=False):
    rec = call["recording"]
    rid = str(rec["id"])
    existing = db.execute("SELECT job FROM rc_imports WHERE recording=?", (rid,)).fetchone()
    if replay and db.execute("SELECT 1 FROM rc_range_jobs WHERE range_id=? AND recording=?", (task_id, rid)).fetchone():
        return False
    if existing and not replay:
        with db:
            db.execute("UPDATE calls SET call_start=? WHERE id=? AND call_start IS NULL",
                       (call_start(call), existing[0]))
        return False
    job = uuid.uuid4().hex
    partial = store / (job + ".upload")
    source = store / (job + ".source")
    try:
        with client.get(rec["contentUri"], "Recording " + rid) as audio, partial.open("xb") as output:
            mime = audio.headers.get_content_type()
            kind = {"audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/wav": "wav",
                    "audio/x-wav": "wav", "audio/wave": "wav"}.get(mime)
            size = 0
            while chunk := audio.read(256 * 1024):
                size += len(chunk)
                if size > LIMIT:
                    raise ValueError("Recording exceeds AuditIQ's 512 MiB limit")
                if size == len(chunk) and not kind and mime == "application/octet-stream":
                    if chunk.startswith(b"RIFF") and chunk[8:12] == b"WAVE":
                        kind = "wav"
                    elif chunk.startswith(b"ID3") or (len(chunk)>1 and chunk[0]==255 and chunk[1]&224==224):
                        kind = "mp3"
                if not kind:
                    raise ValueError("Unsupported recording content type: " + mime)
                output.write(chunk)
            if not size or (audio.headers.get("Content-Length") and size != int(audio.headers["Content-Length"])):
                raise ValueError("Incomplete recording download")
        with db:
            if task_id is not None:
                db.execute("BEGIN IMMEDIATE")
                if not db.execute("SELECT 1 FROM rc_ranges WHERE id=? AND state='Pending'", (task_id,)).fetchone():
                    return False
            if replay:
                claimed = db.execute("INSERT OR IGNORE INTO rc_range_jobs VALUES(?,?,?)", (task_id, rid, job))
                if not claimed.rowcount:
                    return False
            inserted = db.execute("INSERT OR IGNORE INTO rc_imports VALUES(?,?)", (rid, job))
            if not replay and not inserted.rowcount:
                return False
            partial.rename(source)
            db.execute("""INSERT INTO calls(id,agent,booking,kind,created,qa_name,manual_calling_no,manual_call_to_no,call_start)
                          VALUES(?,?,?,?,?,?,?,?,?)""",
                       (job, "", "", kind, int(time.time()), "RingCentral",
                        (call.get("from") or {}).get("phoneNumber", ""),
                        (call.get("to") or {}).get("phoneNumber", ""), call_start(call)))
        print(f"Queued recording {rid} as AuditIQ job {job}", flush=True)
        return True
    except Exception:
        if not db.execute("SELECT 1 FROM calls WHERE id=?", (job,)).fetchone():
            source.unlink(missing_ok=True)
        raise
    finally:
        partial.unlink(missing_ok=True)


def count_calls(client, db, start, end, tfn):
    result = dict(total=0, imported=0, missing=0, no_recording=0,
                  short=0, unknown_duration=0, not_imported=0, dashboard_rows=0)
    seen = set()
    for call in records(client, start, end):
        stamp = call_start(call)
        if stamp is None or not start <= stamp < end or not matches_tfn(call, tfn):
            continue
        identity = call.get("id")
        if identity and identity in seen:
            continue
        if identity:
            seen.add(identity)
        result["total"] += 1
        rec = call.get("recording") or {}
        rid = str(rec.get("id") or "")
        found = False
        if rid:
            for table in ("rc_imports", "rc_range_jobs"):
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                    if db.execute(f"SELECT 1 FROM {table} r JOIN calls c ON c.id=r.job WHERE r.recording=? LIMIT 1", (rid,)).fetchone():
                        found = True
                        break
        if found:
            result["imported"] += 1
        else:
            result["missing"] += 1
            duration = call.get("duration")
            reason = ("no_recording" if not rid or not rec.get("contentUri") else
                      "unknown_duration" if type(duration) not in (int, float) else
                      "short" if duration <= 180 else "not_imported")
            result[reason] += 1
    def phone_key(value):
        digits = "".join(ch for ch in str(value or "") if ch in "0123456789")
        return digits[1:] if len(digits) == 11 and digits.startswith("1") else digits
    db.create_function("phone_key", 1, phone_key)
    result["dashboard_rows"] = db.execute("""SELECT COUNT(*) FROM calls
        WHERE COALESCE(call_start,created)>=? AND COALESCE(call_start,created)<?
        AND (?='' OR phone_key(COALESCE(NULLIF(manual_call_to_no,''),json_extract(report,'$.tfn.call_to_no')))=?)""",
        (start,end,tfn,tfn)).fetchone()[0]
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["list", "one", "watch", "dashboard", "count"])
    parser.add_argument("recording_id", nargs="?")
    parser.add_argument("--start", type=int)
    parser.add_argument("--end", type=int)
    parser.add_argument("--tfn", default="")
    args = parser.parse_args()
    if (args.mode == "one") != bool(args.recording_id):
        parser.error("Use: one RECORDING_ID, list, or watch")
    client = Client()
    store = ROOT / "storage"
    if args.mode == "count":
        if args.start is None or args.end is None or args.start >= args.end:
            parser.error("Invalid count range")
        with sqlite3.connect((store / "audit.sqlite").as_uri() + "?mode=ro", uri=True, timeout=30) as db:
            print(json.dumps(count_calls(client, db, args.start, args.end, args.tfn)))
        return
    if args.mode != "list":
        db = sqlite3.connect((store / "audit.sqlite").as_uri() + "?mode=rw", uri=True, timeout=30)
        db.execute("SELECT call_start, qa_name,manual_calling_no,manual_call_to_no FROM calls LIMIT 0")
        db.execute("CREATE TABLE IF NOT EXISTS rc_imports(recording TEXT PRIMARY KEY, job TEXT NOT NULL UNIQUE)")
        db.execute("CREATE TABLE IF NOT EXISTS rc_cursor(id INTEGER PRIMARY KEY, until_ts INTEGER NOT NULL)")
    if args.mode == "dashboard" and os.getenv("AUDITIQ_MANAGED_RC") == "1":
        import threading
        def stop_with_server():
            sys.stdin.buffer.read()
            os._exit(0)
        threading.Thread(target=stop_with_server, daemon=True).start()
        client.authenticate()
        print("RC_READY", flush=True)
    while True:
        end = int(time.time())
        start = end - 86400
        replay = False
        if args.mode == "dashboard":
            task = db.execute("SELECT id,lo,hi,tfn,replay FROM rc_ranges WHERE state='Pending' ORDER BY id LIMIT 1").fetchone()
            if not task:
                time.sleep(3)
                continue
            task_id, start, end, tfn, replay = task
        if args.mode == "watch":
            row = db.execute("SELECT until_ts FROM rc_cursor WHERE id=1").fetchone()
            if row:
                start = min(start, row[0] - 86400)
        try:
            found = False
            for call in records(client, start, end):
                if args.mode == "dashboard" and not db.execute(
                    "SELECT 1 FROM rc_ranges WHERE id=? AND state='Pending'", (task_id,)
                ).fetchone():
                    break
                if args.mode == "dashboard" and not matches_tfn(call, tfn):
                    continue
                stamp = call_start(call)
                if args.mode == "dashboard" and (stamp is None or not start <= stamp < end):
                    continue
                rec = call.get("recording") or {}
                if not rec.get("id") or not rec.get("contentUri"):
                    continue
                rid = str(rec["id"])
                duration = call.get("duration")
                if not replay and (type(duration) not in (int, float) or not duration > 180):
                    if args.mode == "one" and rid == args.recording_id:
                        print("Skipped: call duration must be known and greater than 180 seconds.")
                        return
                    continue
                if args.mode == "list":
                    print(call.get("startTime"), "Recording ID", rid)
                elif args.mode == "one":
                    if rid != args.recording_id:
                        continue
                    if not enqueue(db, store, client, call):
                        print("Already queued.")
                    return
                else:
                    try:
                        enqueue(db, store, client, call, task_id if args.mode == "dashboard" else None, replay)
                    except HTTPError as error:
                        if error.code != 404 or getattr(error, "stage", None) != "Recording " + rid:
                            raise
                        print(f"Recording {rid}: HTTP 404. Skipping this scan.", flush=True)
                found = True
            if args.mode == "dashboard":
                with db:
                    db.execute("UPDATE rc_ranges SET state='Scan complete' WHERE id=? AND state='Pending'", (task_id,))
                continue
            if args.mode != "watch":
                if not found:
                    print("No matching recorded call over 3 minutes in the last 24 hours.")
                return
            with db:
                db.execute("INSERT OR REPLACE INTO rc_cursor VALUES(1,?)", (end,))
            time.sleep(300)
        except HTTPError as exc:
            if args.mode not in ("watch", "dashboard") or exc.code not in (429, 500, 502, 503, 504):
                raise
            retry = exc.headers.get("Retry-After", "")
            time.sleep(max(60, int(retry) if retry.isdigit() else 300))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, sqlite3.Error, KeyError) as error:
        sys.exit(str(error))

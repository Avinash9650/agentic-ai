# AuditIQ Sales Call Analyzer — React and Node.js

Upload a travel sales call recording or transcript, enter the salesperson and optional booking reference, then open the completed sales report. The dashboard tracks reviewed calls, call-confirmed sales and follow-ups per salesperson. Use this single-user edition on your own computer.

## 1. Install prerequisites on Windows

- [Node.js 24 LTS](https://nodejs.org/en/download). Node serves the prebuilt React dashboard and uses its built-in SQLite driver. The app creates the database automatically.
- Python 3.11 or 3.12 for the included setup commands.
- [Ollama for Windows](https://ollama.com/download/windows). Keep the Ollama app running.
- Internet for the initial model and package downloads. Subsequent processing with the downloaded models happens locally.

## 2. Set up the models and the worker

Extract the ZIP outside any public web root. Open PowerShell in the extracted `auditiq-react-node` folder, where `worker.py` is located.

```powershell
ollama pull qwen2.5:7b
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -c "from faster_whisper import WhisperModel; WhisperModel('base', device='cpu', compute_type='int8')"
```

If you installed Python 3.11, replace `-3.12` with `-3.11`. The last step caches the transcription model. A separate system installation of FFmpeg is optional because faster-whisper uses PyAV.

## 3. Start and test

1. Double-click `start-web.bat` and `start-worker.bat`. Keep both windows open and keep Ollama running. Use one worker with this edition.
2. Open [the local dashboard](http://127.0.0.1:8080). Enter a salesperson and upload `sample-transcript.txt` from this folder. The expected outcome is **Follow-up pending**, with a checked-baggage question and a callback in the report.
3. Upload a short MP3 or WAV you can use for testing. Proceed to long calls after verifying your transcript quality, report and processing speed.

On Linux/macOS, use `node server.mjs` and run `python worker.py` in your Python environment. The web app listens only on `127.0.0.1:8080`. Stop any other app using port 8080 before launching.

## Edit the React dashboard

The current build is included. After changing files in `src/`, rebuild with `npm ci` followed by `npm run build`. Run `npm start` from this folder to serve the dashboard and API.

## Daily workflow

The upload starts a background job. Keep its report page open or reopen it from Recent calls. Recording formats include MP3, WAV, M4A, AAC, FLAC, OGG, OPUS, WebM and MP4. Text transcripts can be UTF-8 TXT, SRT or VTT. Recording limit is 512 MB and transcript limit is 2 MB. Long calls can take substantial time on a CPU.

The report includes a short summary, detailed synopsis, outcome and timestamped evidence when present. Evidence lines are selected directly from the source text after pattern-based redaction. Automatic speaker diarization is pending. For reliable attribution, upload a transcript with salesperson/customer labels already present. Outcomes are based on speech and should be reconciled with actual booking data when needed. Custom Excel scoring and fatal rules are pending configuration.

The SQLite database under `storage` contains salesperson names, booking references and structured reports. Full transcripts are kept in worker memory during processing. Uploaded sources are removed after extraction or failure. While the worker is running it also sweeps expired sources around the 24-hour mark. If the computer or worker is off, expired uploads are handled after restart. Keep this app outside synchronized/public folders and use test or pre-redacted files where possible. Pattern-based redaction may miss spoken or split-out card details. Review reports before sharing them.

## Troubleshooting

- **Queued** for a long time — confirm the worker window is open. One call runs at a time.
- **Ollama HTTP 404** — run `ollama list` and check that the configured model is present.
- **Model is slow or too large** — download a smaller local model with `ollama pull qwen2.5:3b`. Then run `$env:AUDITIQ_MODEL = "qwen2.5:3b"` and `& .\.venv\Scripts\python.exe worker.py` in the same PowerShell window.
- **Failed** — open the call to read the error. After resolving the cause, upload the file again. A source already deleted before an interrupted analysis needs to be uploaded again.
- **Upload rejected** — check file size and format. Compress unusually large WAV recordings locally to a supported audio format.
# agentic-ai

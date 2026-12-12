# AuditIQ — AI Quality Audit CRM

An AI-powered travel call quality auditing system using Google Gemini
Direct Audio API, React.js, Node.js, Python, and SQLite.

## Features

- Direct audio analysis using Google Gemini API
- RingCentral recording integration
- Manual audio and transcript upload
- Automated sales call quality analysis
- 20 predefined QA keyword categories
- Voice of Customer (VOC) generation
- Agent name and airline detection
- Ticket value (TST) extraction
- Call Potential classification (Yes/No)
- Recording duration tracking
- Call summary and detailed synopsis
- Automated Google Sheets synchronization
- SQLite database
- Background processing queue
- Automatic retry for temporary API errors
- Local recording cleanup within 24 hours while the worker runs

## Technology Stack

| Component | Technology |
|---|---|
| Frontend | React.js |
| Backend | Node.js |
| AI Worker | Python |
| AI Model | Google Gemini 3.8 Flash |
| Audio Analysis | Gemini Direct Audio API |
| Database | SQLite |
| Call Integration | RingCentral API |
| Reporting | Google Sheets API |

Ollama, Qwen, and Whisper are no longer required.
No local AI model or dedicated GPU is required.

## Project Structure

    auditiq-react-node/
    ├── src/
    │   ├── main.jsx
    │   └── style.css
    ├── storage/
    ├── .env
    ├── .gitignore
    ├── gemini_provider.py
    ├── ringcentral_import.py
    ├── ringcentral.example.json
    ├── sheets_sync.py
    ├── worker.py
    ├── server.mjs
    ├── schema.sql
    ├── requirements.txt
    ├── package.json
    ├── package-lock.json
    ├── index.html
    └── README.md

## Prerequisites

- Node.js 24 LTS
- Python 3.11 or 3.12
- Git
- Google Gemini API key
- Google Sheets service account credentials
- RingCentral API credentials (optional)
- Active internet connection

## Installation — Windows

Open PowerShell inside the project directory.

### Install Node.js dependencies

    npm ci
    npm run build

### Create Python virtual environment

    py -3.12 -m venv .venv

### Install Python dependencies

    .\.venv\Scripts\python.exe -m pip install -r requirements.txt

## Environment Configuration

Create a .env file in the project root.

    AUDITIQ_PROVIDER=gemini
    AUDITIQ_GEMINI_MODEL=gemini-3.8-flash

    GEMINI_API_KEY=YOUR_GEMINI_API_KEY

    AUDITIQ_SHEETS_KEY=storage/google-sheets-key.json

    AUDITIQ_CLOUD_APPROVED_INPUTS=no
    AUDITIQ_AUDIO_APPROVED_INPUTS=no

Enable the approval settings only for approved, anonymized,
non-confidential inputs. These settings do not anonymize recordings.

Never commit the .env file or actual API credentials to GitHub.

## Start the Application

### Terminal 1 — Node.js Server

    node server.mjs

### Terminal 2 — Gemini AI Worker

    .\.venv\Scripts\python.exe -u .\worker.py

### Open Dashboard

    http://127.0.0.1:8080

Keep the server and worker running.

## RingCentral Integration

RingCentral integration imports call recordings for automated auditing.

Required credentials:

- RC_CLIENT_ID
- RC_CLIENT_SECRET
- RC_JWT

Start the importer according to its configured arguments.

    .\.venv\Scripts\python.exe ringcentral_import.py --help

Credentials must be supplied through the supported environment
variables or interactive credential prompts.

Never hardcode credentials in source files.

## Google Sheets Integration

Place the Google service account credentials at:

    storage/google-sheets-key.json

Enable the Google Sheets API and share the target spreadsheet
with the service account email address.

The worker automatically synchronizes completed audit reports
when Google Sheets integration is configured.

## QA Keyword Categories

1. New booking
2. Sale done
3. Changes
4. Cancellation
5. Spam call
6. Wrong number
7. No voice
8. Hotel
9. Car rental
10. Missed call
11. Airline specific
12. Call drop
13. Irrelevant call
14. Travel agent
15. Sale drop
16. Customer service
17. Low TST
18. EXISTING PAX
19. Spanish call
20. Fare Query

All QA classification rules are maintained in sheets_sync.py.

## Application Workflow

    RingCentral / Manual Audio Upload
                  |
                  v
            Processing Queue
                  |
                  v
         Gemini Direct Audio API
                  |
                  v
          Structured QA Report
                  |
                  v
             SQLite Database
                  |
                  v
       Dashboard + Google Sheets

## Troubleshooting

### HTTP 429

Gemini API rate limit or quota exceeded.

Check the project's RPM, TPM, and RPD limits in Google AI Studio.

### HTTP 503

Gemini service is temporarily unavailable.

The worker supports retries for temporary API failures.

### HTTP 404

Check the configured Gemini model and API availability.

### Recording Not Processing

Verify that the Python worker is running and that the
recording format and size are supported.

### Google Sheets Not Syncing

Verify the service account credentials, spreadsheet
permissions, and Google Sheets configuration.

## Linux Server Deployment

Recommended initial configuration for cloud-based audio analysis:

- Ubuntu 24.04 LTS
- 2–4 vCPU
- 8 GB RAM
- Node.js 24 LTS
- Python 3.12
- Nginx
- HTTPS / SSL
- Systemd background services

Install dependencies:

    npm ci
    npm run build
    python3 -m venv .venv
    .venv/bin/pip install -r requirements.txt

Start backend:

    node server.mjs

Start AI worker:

    .venv/bin/python -u worker.py

Configure systemd for continuous operation.

Authentication, access controls, firewall rules, and HTTPS
must be configured before exposing the application publicly.

## Data Privacy and Security

- Never upload API keys or credentials to GitHub.
- Keep the GitHub repository private.
- Exclude customer recordings, transcripts, and SQLite databases.
- Do not send confidential recordings to the free Gemini API.
- Remove sensitive payment information before cloud processing.
- Local recordings are subject to a 24-hour cleanup policy.
- Local cleanup does not guarantee cloud-side data deletion.
- Review provider retention terms before production deployment.
- AI-generated reports require validation against manual QA
  and actual booking or payment records when applicable.

## Production Capacity

Target workload: approximately 250 recordings per day.

Actual processing capacity depends on recording duration,
Gemini API quotas, model availability, network speed,
and server performance.

Production deployment requires sufficient API quota,
security configuration, and accuracy validation.

## Project Status

- React dashboard: Implemented
- Node.js backend: Implemented
- SQLite database: Implemented
- RingCentral integration: Implemented
- Gemini Direct Audio: Integrated
- Automated QA classification: Integrated
- Google Sheets synchronization: Integrated
- Ollama: Removed
- Whisper: Removed
- Production accuracy validation: In progress
- Cloud deployment: Pending
- Production security validation: Pending

## License

Private and proprietary software.
Unauthorized copying or distribution is prohibited.
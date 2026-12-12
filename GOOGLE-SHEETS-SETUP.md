# AuditIQ Google Sheets setup

The update targets the spreadsheet shared in the request and its tab with gid=0. Once connected, newly completed analyses appear in AuditIQ and append automatically to the sheet. The export sends the nine report fields shown below and the AuditIQ job ID. The recording and full transcript stay in the local processing workflow. Existing reports are not backfilled. Later manual report edits are local; this export is a snapshot of the analysis at the time of sync.

## One-time Google setup

1. In [Google Cloud Console](https://console.cloud.google.com/), select or create a project and enable the **Google Sheets API**.
2. Under **IAM & Admin → Service Accounts**, create an AuditIQ service account. Copy its email address. Create a **JSON** key under its **Keys** tab. Save it privately as `storage\google-sheets-key.json` inside your local AuditIQ project. Do not send or share the JSON key.
3. In your Google Sheet, use **Share** to give the service account email **Editor** access. Keep row 1, columns A–I, as shown below. Leave J empty on first use. The worker will add **AuditIQ Job ID** there so retries can recognize reports already written. You can hide J after it appears.

## Install the update

1. Stop the Python worker with Ctrl+C. Copy `worker.py`, `sheets_sync.py`, and `requirements.txt` from the ZIP into your existing `auditiq-react-node` folder. Let Windows replace the matching files.
2. From that folder in PowerShell, run:

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   $env:AUDITIQ_SHEETS_KEY = "$PWD\storage\google-sheets-key.json"
   $env:AUDITIQ_MODEL = "qwen2.5:3b"
   .\.venv\Scripts\python.exe worker.py
   ```

   The PowerShell variables apply to that terminal. Set them again if you open a new terminal. Without the key variable, the worker processes calls locally.

3. Keep Ollama and the Node dashboard running. Upload a test recording and click **Analyze**. After the report is ready, verify a row appears in Google Sheets and the worker prints `Google Sheets synced report ...`. A Google error leaves the dashboard report available and the worker retries after 60 seconds.

| Sheet column | Value |
|---|---|
| Date | Report generation date and time in IST |
| Agent Name | Detected agent name |
| Airline | Airline from the report |
| TST | Ticket value |
| Keyword | Report subject |
| VOC | Voice of Customer |
| Call Potential | Existing report outcome |
| TFN no. | Call To No. |
| Calling no. | Calling No. |

Manual phone values entered at upload take precedence. Unknown values are blank. A failed analysis does not create a Sheet row.

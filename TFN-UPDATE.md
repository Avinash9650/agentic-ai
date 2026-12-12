# AuditIQ TFN report update

1. Let any active job finish. Stop the Node server and worker with Ctrl+C in their respective PowerShell windows.
2. Extract this update. Copy its files and folders into the existing project folder containing server.mjs. Choose Replace the files in the destination when prompted. Keep the existing storage folder and Python environment.
3. Run the following command in the project folder to use the pinned audio dependency.

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

4. Start the dashboard with `node server.mjs`. In a second PowerShell window, keep Ollama open and start the worker.

   ```powershell
   $env:AUDITIQ_MODEL = "qwen2.5:3b"
   .\.venv\Scripts\python.exe worker.py
   ```

5. Open http://127.0.0.1:8080 and refresh with Ctrl+F5. Enter a QA name and upload sample-tfn-transcript.txt or a real MP3. Open a Report Ready call to view or download the TFN report.

The report contains Date, Agent Name, Calling No., Call To No., Subject, Airline Discussed, TST (Ticket Value), VOC (Voice of Customer), and QA Name. Call dates and origin/destination phone numbers need to be identifiable from the call or transcript. Missing values show Not captured. The database is updated in place. Existing reports stay accessible and newly captured fields apply to new uploads.

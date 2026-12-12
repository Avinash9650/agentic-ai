"""Export completed AuditIQ reports to a private Google spreadsheet."""
from datetime import datetime, timedelta, timezone
import json
import os
import re
import time
from urllib.parse import quote

HEADERS = ["Date", "Agent Name", "Airline", "TST", "Keyword", "VOC",
           "Call Potential", "TFN no.", "Calling no."]
ID_HEADER = "AuditIQ Job ID"
MARKETING_KEYWORDS = (
    "New booking", "Customer service", "Changes", "Cancellation", "Fare Query", "Airline specific",
    "Sale done", "Sale drop", "Missed call", "No voice", "Wrong number", "Call drop",
    "Spam call", "Irrelevant call", "Spanish call", "Hotel", "Car rental", "EXISTING PAX",
    "Travel", "Low TST",
)
KEYWORD_LABELS = {keyword.casefold(): keyword for keyword in MARKETING_KEYWORDS}
DEFAULT_SHEET = "1jYapLP1hrZR9UXIxxshsRUGGKy4eQvFMC_FqZWqOMkg"
IST = timezone(timedelta(hours=5, minutes=30))


def prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS sheets_outbox (
        call_id TEXT PRIMARY KEY,
        next_attempt INTEGER NOT NULL DEFAULT 0,
        synced INTEGER NOT NULL DEFAULT 0
    )""")


def duration_text(seconds):
    if type(seconds) is not int or seconds < 0:
        return ""
    hours, remaining = divmod(seconds, 3600)
    minutes, seconds = divmod(remaining, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def parse_tst_amount(ticket_value):
    if ticket_value is None or isinstance(ticket_value, bool):
        return None
    if isinstance(ticket_value, (int, float)):
        return float(ticket_value)
    match = re.search(r"\d+(?:,\d{3})*(?:\.\d+)?", str(ticket_value))
    if not match:
        return None
    try:
        return float(match.group(0).replace(",", ""))
    except ValueError:
        return None


def hotel_booking_inquiry(voc):
    return bool(re.search(
        r"\b(?:room availability|(?:hotel|room) (?:rates?|availability)|"
        r"(?:another|extra|additional) night(?:'s)? booking for (?:the same |a |the )?hotel|"
        r"(?:book|reserve|looking for|availability of)\b[^.!?]{0,40}\b(?:hotel|room))\b",
        str(voc or ""), re.I,
    ))


def travel_service_inquiry(voc):
    return bool(re.search(
        r"\b(?:baggage (?:fees?|charges?|allowance|addition|add)|"
        r"(?:second|extra|additional|checked) bag\b[^.!?]{0,45}\b(?:fees?|charge|add|addition)|"
        r"fees?\b[^.!?]{0,35}\b(?:second|extra|additional|checked) bag|"
        r"seat (?:fees?|charges?|selection|assignment)|wheelchair assistance|"
        r"meal\s+(?:addition|add|request|preference)|check[- ]?in|"
        r"\b(?:tfn|ktn)\b[^.!?]{0,25}\b(?:number|add|adding)|"
        r"frequent\s+flyer\s+(?:number|mile|add|adding)|"
        r"medical\s+(?:concern|issue|request|assistance)|"
        r"(?:carry|transport|travel\s+with)\b[^.!?]{0,35}\b(?:ashes|pet|dog|cat)\b|"
        r"(?:ashes|pet)\b[^.!?]{0,35}\b(?:carry|transport|fly|flight|travel)\b)\b",
        str(voc or ""), re.I,
    ))


def normalize_keyword(value, voc):
    key = str(value or "").strip().casefold()
    if key == "travel agent":
        key = "travel"
    description = str(voc or "")
    has_flight_transaction = bool(re.search(
        r"\b(?:book|rebook|change|modify|cancel|refund)\b[^.!?]{0,35}\b(?:flight|ticket|reservation|itinerary|booking)\b",
        description, re.I,
    ))

    # Keep Sale done intact when already marked
    if key == "sale done":
        return "Sale done"

    # Travel agent calling for pax booking (any scenario)
    if re.search(r"\btravel\s+agent\b", description, re.I) and re.search(
        r"\b(?:calling|called|call|pax|passenger|booking|reservation|client|customer)\b", description, re.I,
    ):
        return "Travel"

    # Non-English / Spanish / language barrier
    if key == "spanish call" or re.search(
        r"\b(?:spanish|non[- ]?english|language\s+barrier|doesn'?t\s+speak\s+english|not\s+speaking\s+english)\b",
        description, re.I,
    ):
        return "Spanish call"

    # Wrong number: non-airline / insurance / cargo
    if re.search(
        r"\b(?:insurance\s+(?:claim|policy|quote|concern|issue|coverage)|"
        r"cargo\s+(?:booking|shipment|shipping|rate|rates|concern|issue|inquiry))\b",
        description, re.I,
    ) and not has_flight_transaction:
        return "Wrong number"

    # 1. Existing policy / loyalty / lounge rules
    if key in {"", "customer service"} and re.search(
        r"\b(?:unaccompanied[ -]minor policy|unmr policy|(?:united )?mileage\s*plus shopping|"
        r"firms code|lounge (?:policy|access|hours))\b",
        description, re.I,
    ) and not re.search(
        r"\b(?:book|change|cancel|rebook)\b[^.!?]{0,35}\b(?:flight|ticket|reservation|itinerary)\b",
        description, re.I,
    ):
        return "Irrelevant call"

    # 2. Cancelled booking refund status
    if key in {"", "customer service", "existing pax", "changes", "cancellation"} and re.search(
        r"\b(?:refund status|status of (?:the |their |a )?refund|refund (?:update|progress))\b", description, re.I,
    ) and re.search(r"\b(?:already|previously) cancel(?:l)?ed\b", description, re.I):
        return "Irrelevant call"

    # 3. Lost / delayed / damaged baggage (non-sale baggage claim issues)
    if key in {"", "customer service", "airline specific", "existing pax", "travel"} and re.search(
        r"\b(?:lost|missing|delayed|damaged|misplaced)\s+(?:baggage|luggage|bag|suitcase)\b|"
        r"\b(?:baggage|luggage)\s+(?:claim|lost|missing|delayed|damaged|not arrived)\b",
        description, re.I,
    ):
        return "Irrelevant call"

    # 4. Login / account / booking access issues
    if key in {"", "customer service", "airline specific", "existing pax", "travel"} and re.search(
        r"\b(?:unable to|can(?:not|'t)|trouble|issue|problem|error|failed)\b[^.!?]{0,35}\b(?:log\s*in|sign\s*in|access)\b|"
        r"\b(?:log\s*in|login|sign\s*in|user\s*id|account|password)\s+(?:issue|problem|error|locked|reset|not working)\b|"
        r"\b(?:unable to|can(?:not|'t))\s+(?:access|view|open|retrieve|pull up)\s+(?:the |their |my |a )?(?:booking|reservation|account|itinerary)\b",
        description, re.I,
    ) and not has_flight_transaction:
        return "Irrelevant call"

    # 5. Hotel issues / complaints / refunds (distinct from new hotel booking inquiries)
    if key in {"", "hotel", "customer service", "existing pax", "travel"} and not hotel_booking_inquiry(description) and re.search(
        r"\bhotel\s+(?:issue|problem|complaint|refund|cancel(?:l)?ation|check[- ]?in|dispute|charge)\b|"
        r"\b(?:issue|problem|complaint|refund)\b[^.!?]{0,35}\bhotel\b",
        description, re.I,
    ):
        return "Irrelevant call"

    # 5b. Voucher booking inquiry (no sale / irrelevant)
    if re.search(r"\bvoucher\s+booking\b", description, re.I) and not has_flight_transaction:
        return "Irrelevant call"

    # 6. Hotel booking inquiry
    if key in {"", "call drop", "customer service", "fare query", "new booking", "hotel"} and (
        hotel_booking_inquiry(description) or key == "hotel"
    ):
        return "Hotel"

    # 6b. Car rental
    if key == "car rental" or re.search(r"\bcar\s+rental\b", description, re.I):
        return "Car rental"

    # 7. Passport & document-only queries (also overrides "changes" / "existing pax" when no flight transaction)
    if key in {"", "travel", "airline specific", "customer service", "changes", "existing pax", "fare query"} and re.search(
        r"\b(?:passport\s+(?:validity|expir\w*)|(?:validity|expir\w*)\s+(?:of\s+)?(?:the\s+)?passport|"
        r"passport\b[^.!?]*\b(?:valid|expir\w*)|"
        r"(?:travel\s+)?(?:doc(?:ument)?s?|paperwork)\s+(?:required|needed|requirement|query|inquiry|check|for\s+(?:travel|flight|flying|international))|"
        r"(?:what|which)\s+(?:doc(?:ument)?s?|paperwork|id)\b[^.!?]{0,35}\b(?:need|needed|required|carry|bring)|"
        r"(?:visa|id|identification|entry|boarding)\s+(?:requirements?|documents?|rules?|policy|query|inquiry))\b",
        description, re.I,
    ) and not has_flight_transaction:
        return "Irrelevant call"

    # 8. Credit card promotions
    if key in {"", "airline specific", "customer service"} and re.search(
        r"\bcredit[ -]card (?:offer|promotion)\b", description, re.I
    ) and not re.search(r"\b(?:booking|book|reservation|ticket|refund|payment)\b", description, re.I):
        return "Irrelevant call"

    # 9. Date of birth change (catches any DOB / date of birth update regardless of upstream keyword)
    if re.search(
        r"\b(?:change|update|correct|modify|fix|edit)\b[^.!?]{0,45}\b(?:date\s+of\s+birth|d\.?o\.?b\.?|birth\s*date)\b|"
        r"\b(?:date\s+of\s+birth|d\.?o\.?b\.?|birth\s*date)\b[^.!?]{0,35}\b(?:change|update|correction|modification|wrong|incorrect)\b",
        description, re.I,
    ):
        return "Irrelevant call"

    # Existing pax speaking with a specific agent regarding booking
    if re.search(
        r"\b(?:speak|talk|connect)\b[^.!?]{0,30}\b(?:specific\s+agent|particular\s+agent|agent)\b[^.!?]{0,30}\b(?:booking|reservation)\b",
        description, re.I,
    ):
        return "EXISTING PAX"

    # Child addition in existing booking -> Changes
    if re.search(r"\b(?:child|infant)\s+(?:addition|add)\b[^.!?]{0,30}\b(?:booking|reservation|existing)\b", description, re.I):
        return "Changes"

    # UNFM addition -> New booking
    if re.search(r"\bunfm\s+(?:addition|add)\b", description, re.I):
        return "New booking"

    # Customer service inquiries (seat, baggage, wheelchair, meal, confirmation status, check-in, TFN/KTN, FF, medical, ashes, pet)
    if travel_service_inquiry(description) or re.search(
        r"\b(?:booking|reservation)\s+(?:confirmed\s+or\s+not|confirmation\s+status|is\s+confirmed)\b",
        description, re.I,
    ):
        if key not in {"changes", "cancellation", "new booking", "hotel", "car rental"}:
            return "Customer service"

    return KEYWORD_LABELS.get(key, "")


def report_row(call, layout):
    report = json.loads(call["report"])
    tfn = report.get("tfn") or {}
    voc = tfn.get("voc")
    keyword = normalize_keyword(tfn.get("keyword"), voc)
    tst_amount = parse_tst_amount(tfn.get("ticket_value"))
    if tst_amount is not None and 0 < tst_amount < 150 and keyword != "Sale done":
        keyword = "Irrelevant call"

    date = datetime.fromtimestamp(report["generated_at"], IST).strftime("%d %b %Y %H:%M:%S")
    values = dict(zip([*HEADERS, ID_HEADER], [
        date,
        tfn.get("agent_name") or call["agent"],
        call.get("manual_airline") or tfn.get("airline") or "",
        tfn.get("ticket_value") or "",
        keyword,
        voc or "",
        "Yes" if keyword not in {"Irrelevant call", "Wrong number", "Spanish call", "No voice", "Airline specific"} and (report.get("call_potential") is True
            or (keyword == "Hotel" and hotel_booking_inquiry(voc))
            or (keyword == "Customer service" and travel_service_inquiry(voc))
            or str(report.get("outcome") or "").strip().casefold() in {
            "confirmed on call", "follow-up pending"
        }) else "No",
        call.get("manual_call_to_no") or tfn.get("call_to_no") or "",
        call.get("manual_calling_no") or tfn.get("calling_no") or "",
        call["id"],
    ]))
    values["Duration"] = duration_text(report.get("duration_seconds"))
    return [values[column] for column in layout]


class SheetsSync:
    def __init__(self, key_file):
        self.key_file = key_file
        self.session = None
        self.spreadsheet = os.getenv("AUDITIQ_SHEETS_ID", DEFAULT_SHEET)
        self.gid = os.getenv("AUDITIQ_SHEETS_GID", "0")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", self.spreadsheet) or not self.gid.isdecimal():
            raise ValueError("Invalid spreadsheet ID or tab gid")
        self.base = "https://sheets.googleapis.com/v4/spreadsheets/" + self.spreadsheet

    def request(self, method, suffix="", **options):
        if self.session is None:
            from google.auth.transport.requests import AuthorizedSession
            from google.oauth2.service_account import Credentials
            credentials = Credentials.from_service_account_file(
                self.key_file, scopes=["https://www.googleapis.com/auth/spreadsheets"]
            )
            self.session = AuthorizedSession(credentials, refresh_timeout=15)
        response = self.session.request(method, self.base + suffix, timeout=15, **options)
        if not response.ok:
            raise RuntimeError(f"Google Sheets HTTP {response.status_code}")
        return response.json()

    def append_once(self, call):
        metadata = self.request("GET", params={"fields": "sheets(properties(sheetId,title))"})
        tab = next((entry["properties"]["title"] for entry in metadata.get("sheets", [])
                    if str(entry["properties"]["sheetId"]) == self.gid), None)
        if tab is None:
            raise RuntimeError("Google Sheets tab gid was not found")
        tab = "'" + tab.replace("'", "''") + "'"

        def path(cells):
            return "/values/" + quote(f"{tab}!{cells}", safe="")

        rows = self.request("GET", path("A1:K1")).get("values", [])
        header = rows[0] if rows else []
        aliases = {name.casefold(): name for name in [*HEADERS, "Duration", ID_HEADER]}
        aliases["airline name"] = "Airline"
        layout = [aliases.get(str(value).strip().casefold()) for value in header]
        expected = set(HEADERS)
        if "Duration" in layout:
            expected.add("Duration")
        has_id = bool(layout) and layout[-1] == ID_HEADER
        data_columns = layout[:-1] if has_id else layout
        if len(data_columns) != len(expected) or set(data_columns) != expected:
            raise RuntimeError("Google Sheets row 1 headers do not match the AuditIQ layout")
        if not has_id:
            layout.append(ID_HEADER)
        last_column = chr(ord("A") + len(layout) - 1)
        ids = self.request("GET", path(f"{last_column}1:{last_column}")).get("values", [])
        if not ids and not has_id:
            self.request("PUT", path(f"{last_column}1"), params={"valueInputOption": "RAW"},
                         json={"values": [[ID_HEADER]]})
        elif not ids or ids[0] != [ID_HEADER]:
            raise RuntimeError(f"Google Sheets column {last_column} must be headed {ID_HEADER}")
        if any(row == [call["id"]] for row in ids[1:]):
            return
        self.request("POST", path(f"A:{last_column}") + ":append",
                     params={"valueInputOption": "RAW", "insertDataOption": "INSERT_ROWS"},
                     json={"values": [report_row(call, layout)]})

    def send_next(self, db):
        call = db.execute("""SELECT calls.* FROM sheets_outbox
            JOIN calls ON calls.id=sheets_outbox.call_id
            WHERE synced=0 AND next_attempt<=? AND calls.status='Report Ready'
            ORDER BY next_attempt, calls.created LIMIT 1""", (int(time.time()),)).fetchone()
        if not call:
            return
        try:
            # Export every Report Ready call; there is no minimum recording duration.
            self.append_once(dict(call))
        except Exception as exc:
            message = str(exc) if type(exc) is RuntimeError else type(exc).__name__
            print(f"Google Sheets sync pending ({message}). Retrying in 60 seconds.", flush=True)
            db.execute("UPDATE sheets_outbox SET next_attempt=? WHERE call_id=?",
                       (int(time.time()) + 60, call["id"]))
            return
        db.execute("UPDATE sheets_outbox SET synced=1 WHERE call_id=?", (call["id"],))
        print(f"Google Sheets synced report {call['id']}.", flush=True)
import csv
import sys
import os
from typing import List, Dict, Optional, Tuple
from datetime import datetime
import re
import platform

from playwright.sync_api import sync_playwright
from bs4 import BeautifulSoup  # type: ignore

SEARCH_URL = "https://myeclerk.myorangeclerk.com/Cases/search"

CSV_COLUMNS = [
    "case_number",
    "filing_date",
    "case_type",
    "status",
    "judge_name",
    "location_division",
    "ucn",
    "plaintiff_name",
    "plaintiff_attorney",
    "plaintiff_attorney_phone",
    "defendant_name",
    "defendant_attorney",
    "defendant_attorney_phone",
    "case_outcome",
    "final_judgment_date",
    "writ_of_possession_issued",
    "writ_of_possession_issued_date",
    "writ_of_possession_posted",
    "writ_of_possession_posted_date",
    "writ_of_possession_status",
    "days_from_filing_to_judgment",
    "days_from_judgment_to_possession",
    "total_documents_count",
    "public_pdf_count",
    "non_public_document_count",
    "vor_document_count",
    "most_recent_document_date",
    "most_recent_document_description",
    "complaint_filed_date",
    "summons_issued_date",
    "offense_date",
    "charge_description",
    "disposition",
    "citation_number",
    "date_scraped",
    "dob_from_table",
]

DATE_FORMATS = ["%m/%d/%Y", "%m/%d/%y"]
PHONE_RE = re.compile(r"(\d{3}-\d{3}-\d{4})", re.MULTILINE | re.DOTALL)

# Detect if running on Mac
IS_MAC = platform.system() == "Darwin"


def parse_date(text: str) -> Optional[datetime]:
    text = (text or "").strip()
    if not text:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def date_diff_days(start: Optional[datetime], end: Optional[datetime]) -> str:
    if not start or not end:
        return ""
    return str((end - start).days)


def find_panel_by_heading(soup: BeautifulSoup, target: str) -> Optional[BeautifulSoup]:
    target_lower = target.lower()
    for panel in soup.select("div.panel"):
        heading = panel.find(class_=lambda c: c and "panel-heading" in c)
        if heading and target_lower in heading.get_text(" ", strip=True).lower():
            return panel
    return None


def parse_case_header(soup: BeautifulSoup) -> Dict[str, str]:
    """
    Parse the Case Header panel which uses Bootstrap div.row structure.
    """
    panel = find_panel_by_heading(soup, "Case Header")
    result = {
        "case_type": "",
        "filing_date": "",
        "location_division": "",
        "ucn": "",
        "judge_name": "",
        "status": "",
        "citation_number": "",
        "compliance_date": "",
    }
    if not panel:
        return result

    panel_body = panel.find(class_="panel-body")
    if not panel_body:
        panel_body = panel

    mapping: Dict[str, str] = {}

    for row in panel_body.find_all("div", class_="row", recursive=True):
        cols = row.find_all("div", recursive=False)
        if len(cols) >= 2:
            label = cols[0].get_text(" ", strip=True).rstrip(":").lower()
            value = cols[1].get_text(" ", strip=True)
            if label:
                mapping[label] = value
        elif len(cols) == 1:
            text = cols[0].get_text(" ", strip=True).rstrip(":")
            _ = text

    label_map = {
        "case_type": ["case type"],
        "filing_date": ["date filed"],
        "location_division": ["location"],
        "ucn": ["ucn"],
        "judge_name": ["judge"],
        "status": ["status"],
        "citation_number": ["citation number"],
        "compliance_date": ["compliance date"],
    }

    for key, label_variants in label_map.items():
        for lv in label_variants:
            for lbl, val in mapping.items():
                if lv in lbl:
                    result[key] = val
                    break
            if result[key]:
                break

    return result


def parse_parties(soup: BeautifulSoup) -> Dict[str, str]:
    panel = find_panel_by_heading(soup, "Parties")
    plaintiffs: List[str] = []
    defendants: List[str] = []
    pl_attys: List[str] = []
    def_attys: List[str] = []
    pl_phones: List[str] = []
    def_phones: List[str] = []

    if panel:
        table = panel.find("table")
        if table:
            for row in table.find_all("tr"):
                cells = row.find_all("td")
                if len(cells) < 2:
                    continue
                name = cells[0].get_text(" ", strip=True)
                role = cells[1].get_text(" ", strip=True).lower()
                attorney = cells[2].get_text(" ", strip=True) if len(cells) > 2 else ""
                phone = cells[3].get_text(" ", strip=True) if len(cells) > 3 else ""

                if not name or ("name" in name.lower() and "type" in role):
                    continue

                if "no attorney" in attorney.lower():
                    attorney_clean = "None"
                else:
                    attorney_clean = attorney.strip() or "None"

                if phone:
                    phones = PHONE_RE.findall(phone)
                    phone_clean = phones[0] if phones else phone
                else:
                    phones = PHONE_RE.findall(attorney)
                    phone_clean = phones[0] if phones else ""

                if "plaintiff" in role:
                    plaintiffs.append(name)
                    if attorney_clean.lower() != "none":
                        pl_attys.append(attorney_clean)
                    if phone_clean:
                        pl_phones.append(phone_clean)
                elif "defendant" in role:
                    defendants.append(name)
                    if attorney_clean.lower() != "none":
                        def_attys.append(attorney_clean)
                    if phone_clean:
                        def_phones.append(phone_clean)

    def join_or_none(items: List[str]) -> str:
        uniq = sorted(set(i for i in items if i))
        if not uniq:
            return "None"
        return "; ".join(uniq)

    def join_phones(items: List[str]) -> str:
        uniq = sorted(set(i for i in items if i))
        return "; ".join(uniq)

    return {
        "plaintiff_name": "; ".join(sorted(set(plaintiffs))),
        "plaintiff_attorney": join_or_none(pl_attys),
        "plaintiff_attorney_phone": join_phones(pl_phones),
        "defendant_name": "; ".join(sorted(set(defendants))),
        "defendant_attorney": join_or_none(def_attys),
        "defendant_attorney_phone": join_phones(def_phones),
    }


def parse_charge_details(soup: BeautifulSoup) -> Dict[str, str]:
    panel = find_panel_by_heading(soup, "Charge Details")
    result = {
        "offense_date": "",
        "charge_description": "",
        "plea": "",
        "arrest": "",
        "disposition": "",
        "sentence": "",
    }
    if not panel:
        return result

    table = panel.find("table")
    if not table:
        return result

    body_rows = [r for r in table.find_all("tr") if r.find_all("td")]
    if not body_rows:
        return result
    row = body_rows[0]
    cells = row.find_all("td")
    fields = ["offense_date", "charge_description", "plea", "arrest", "disposition", "sentence"]
    for idx, field in enumerate(fields):
        if idx < len(cells):
            result[field] = cells[idx].get_text(" ", strip=True)

    return result


def parse_docket_events(soup: BeautifulSoup, case_status: str = "") -> Dict[str, str]:
    panel = find_panel_by_heading(soup, "Docket Events")
    base = {
        "total_documents_count": "0",
        "public_pdf_count": "0",
        "non_public_document_count": "0",
        "vor_document_count": "0",
        "most_recent_document_date": "",
        "most_recent_document_description": "",
        "complaint_filed_date": "",
        "summons_issued_date": "",
        "final_judgment_date": "",
        "writ_of_possession_issued": "No",
        "writ_of_possession_issued_date": "",
        "writ_of_possession_posted": "No",
        "writ_of_possession_posted_date": "",
        "writ_of_possession_status": "Not Issued",
        "case_outcome": "",
    }
    if not panel:
        return base

    table = panel.find("table")
    if not table:
        return base

    event_rows: List[Tuple[str, str, BeautifulSoup]] = []
    for row in table.find_all("tr"):
        cells = row.find_all("td")
        if len(cells) < 2:
            continue
        date_text = cells[0].get_text(" ", strip=True)
        desc_text = cells[1].get_text(" ", strip=True)
        if not date_text or not desc_text:
            continue
        event_rows.append((date_text, desc_text, row))

    if not event_rows:
        return base

    total_docs = len(event_rows)
    public_count = 0
    non_public_count = 0
    vor_count = 0

    final_judgment_date = ""
    complaint_date = ""
    summons_date = ""
    writ_issued_date = ""
    writ_posted_date = ""

    for date_text, desc_text, row in event_rows:
        lower = desc_text.lower()

        for icon in row.select("span.glyphicons, span.glyphicon, i.glyphicons"):
            cls = " ".join(icon.get("class") or []).lower()
            title = (icon.get("title") or "").lower()

            if "gl-green" in cls:
                public_count += 1
            elif "gl-orange" in cls:
                non_public_count += 1
            elif "gl-gold" in cls:
                vor_count += 1
            elif "gl-blue" in cls:
                pass
            elif "gl-red" in cls:
                pass
            elif "public document" in title and "non" not in title:
                public_count += 1
            elif "non-public" in title or "non public" in title:
                non_public_count += 1
            elif "vor" in title:
                vor_count += 1

        if "final judgment" in lower and not final_judgment_date:
            final_judgment_date = date_text

        if "complaint" in lower and not complaint_date:
            complaint_date = date_text

        if "summons" in lower and not summons_date:
            summons_date = date_text

        if "writ of possession" in lower:
            if "issued" in lower and not writ_issued_date:
                writ_issued_date = date_text
            if ("returned" in lower or "posted" in lower) and not writ_posted_date:
                writ_posted_date = date_text

    most_recent_date, most_recent_desc, _ = event_rows[0]

    writ_issued = "Yes" if writ_issued_date else "No"
    writ_posted = "Yes" if writ_posted_date else "No"

    if writ_issued_date and writ_posted_date:
        writ_status = "Issued and Posted"
    elif writ_issued_date:
        writ_status = "Issued but not Posted"
    else:
        writ_status = "Not Issued"

    case_outcome = ""
    dismissal_text = " ".join(desc.lower() for _, desc, _ in event_rows)

    if writ_issued_date or writ_posted_date:
        case_outcome = "Plaintiff Won - Eviction Granted"
    elif "dismissed" in dismissal_text or "voluntary dismissal" in dismissal_text:
        case_outcome = "Dismissed/Settled"
    elif final_judgment_date:
        fj_rows = [desc.lower() for _, desc, _ in event_rows if "final judgment" in desc.lower()]
        fj_text = " ".join(fj_rows)
        if "for defendant" in fj_text:
            case_outcome = "Defendant Won - Eviction Denied"

    status_lower = (case_status or "").lower()
    if not case_outcome:
        if status_lower.startswith("open"):
            case_outcome = "Pending"
        elif "closed" in status_lower:
            case_outcome = "Unknown - Closed"

    return {
        "total_documents_count": str(total_docs),
        "public_pdf_count": str(public_count),
        "non_public_document_count": str(non_public_count),
        "vor_document_count": str(vor_count),
        "most_recent_document_date": most_recent_date,
        "most_recent_document_description": most_recent_desc,
        "complaint_filed_date": complaint_date,
        "summons_issued_date": summons_date,
        "final_judgment_date": final_judgment_date,
        "writ_of_possession_issued": writ_issued,
        "writ_of_possession_issued_date": writ_issued_date,
        "writ_of_possession_posted": writ_posted,
        "writ_of_possession_posted_date": writ_posted_date,
        "writ_of_possession_status": writ_status,
        "case_outcome": case_outcome,
    }


def scrape_case_detail_html(page_html: str) -> Dict[str, str]:
    soup = BeautifulSoup(page_html, "html.parser")

    header = parse_case_header(soup)
    parties = parse_parties(soup)
    charges = parse_charge_details(soup)
    docket = parse_docket_events(soup, header.get("status", ""))

    filing_dt = parse_date(header.get("filing_date", ""))
    final_judgment_dt = parse_date(docket.get("final_judgment_date", ""))
    writ_posted_dt = parse_date(docket.get("writ_of_possession_posted_date", ""))

    days_filing_to_judgment = date_diff_days(filing_dt, final_judgment_dt)
    days_judgment_to_possession = date_diff_days(final_judgment_dt, writ_posted_dt)

    result: Dict[str, str] = {}
    result.update(header)
    result.update(parties)
    result.update(charges)
    result.update(docket)
    result["days_from_filing_to_judgment"] = days_filing_to_judgment
    result["days_from_judgment_to_possession"] = days_judgment_to_possession
    return result


def get_results_table_locator(page):
    """
    Find the visible results table whose header row contains 'Case Number' and 'Status'.
    """
    tables = page.locator("table")
    count = tables.count()
    for i in range(count):
        t = tables.nth(i)
        if not t.is_visible():
            continue
        try:
            header = t.locator("tr").first
            header_text = header.inner_text(timeout=3000).lower()
        except Exception:
            continue
        if "case number" in header_text and "status" in header_text:
            return t
    return None


def scrape_results_table_basic(page) -> List[Dict[str, str]]:
    """
    Snapshot the results table into a list of dicts using Playwright.
    """
    results: List[Dict[str, str]] = []

    table = get_results_table_locator(page)
    if table is None:
        print("[WARN] Could not find visible results table.")
        return results

    header_cells = table.locator("tr").first.locator("th,td")
    h_count = header_cells.count()
    col_map: Dict[str, int] = {}
    for idx in range(h_count):
        text = header_cells.nth(idx).inner_text().strip().lower()
        if "case" in text and "number" in text:
            col_map["case_number"] = idx
        elif "description" in text or "name" in text or "style" in text or "party" in text:
            col_map["description"] = idx
        elif "type" in text:
            col_map["type"] = idx
        elif "status" in text:
            col_map["status"] = idx
        elif "dob" in text or "birth" in text:
            col_map["dob"] = idx
        elif "judge" in text:
            col_map["judge"] = idx
        elif "date" in text or "filed" in text:
            col_map["date"] = idx

    rows = table.locator("tbody tr")
    row_count = rows.count()

    def get_cell_by_key(cells_locator, key: str) -> str:
        idx = col_map.get(key)
        if idx is None:
            return ""
        if idx >= cells_locator.count():
            return ""
        return cells_locator.nth(idx).inner_text().strip()

    for i in range(row_count):
        row = rows.nth(i)
        cells = row.locator("td")
        if cells.count() == 0:
            continue

        link_locator = row.locator("a.caseLink")
        if link_locator.count() == 0:
            link_locator = row.locator("a")
        if link_locator.count() == 0:
            continue

        link = link_locator.first
        try:
            case_number = link.inner_text().strip()
        except Exception:
            case_number = ""

        description = get_cell_by_key(cells, "description")
        case_type = get_cell_by_key(cells, "type")
        status = get_cell_by_key(cells, "status")
        dob = get_cell_by_key(cells, "dob")
        judge = get_cell_by_key(cells, "judge")
        filing_date = get_cell_by_key(cells, "date")

        results.append(
            {
                "case_number": case_number,
                "row_index": i,
                "description": description,
                "case_type": case_type,
                "status": status,
                "dob_from_table": dob,
                "judge_name": judge,
                "filing_date": filing_date,
            }
        )

    return results


def scrape_range(date_label: str) -> List[Dict[str, str]]:
    out_records: List[Dict[str, str]] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False, slow_mo=50)
        context = browser.new_context()

        # Main page with results table
        main_page = context.new_page()
        main_page.goto(SEARCH_URL)

        print()
        print("=================================================================")
        print("In the browser window:")
        print("  1. Choose the eviction case type from the dropdown.")
        print("  2. Set Date From and Date To for THIS chunk.")
        print("  3. Complete the CAPTCHA.")
        print("  4. Click Search.")
        print("  5. On the results page, change 'Show X entries' to 'All'.")
        print("Wait until the whole table of cases is visible.")
        print("=================================================================")
        input("When the big table is ready, press Enter here in Terminal... ")

        # Snapshot the entire results table
        basic_rows = scrape_results_table_basic(main_page)
        total_cases = len(basic_rows)
        print(f"[INFO] Found {total_cases} cases in the visible results table.")

        if total_cases == 0:
            browser.close()
            return out_records

        # Process each case by middle-clicking OR Cmd+Click (Mac) / Ctrl+Click (Windows)
        # to open in new tab - exactly like a human would
        for idx, row in enumerate(basic_rows, start=1):
            case_number = row["case_number"]
            row_index = row["row_index"]
            print(f"[INFO] Processing case {idx} of {total_cases}: {case_number}")

            detail_data = {}

            try:
                # Find the results table on the main page
                table = get_results_table_locator(main_page)
                if table is None:
                    print(f"[WARN] Results table not found, skipping {case_number}")
                    continue

                # Find the specific link for this case in the table
                rows_locator = table.locator("tbody tr")
                target_row = rows_locator.nth(row_index)

                link_locator = target_row.locator("a.caseLink")
                if link_locator.count() == 0:
                    link_locator = target_row.locator("a")
                if link_locator.count() == 0:
                    print(f"[WARN] Could not find link for {case_number}, skipping.")
                    continue

                link = link_locator.first

                # Open link in new tab using middle-click (button=1)
                # This works on both Mac and Windows/Linux
                # Middle-click = "Open Link in New Tab" in all browsers
                with context.expect_page() as new_page_info:
                    link.click(button="middle")

                # Get the new tab that was opened
                detail_page = new_page_info.value

                # Wait for the new tab to load the case detail page
                detail_page.wait_for_load_state("domcontentloaded")
                detail_page.wait_for_selector(
                    "div.panel-heading:has-text('Case Header')",
                    timeout=60000
                )

                # Scrape the detail page
                detail_html = detail_page.content()
                detail_data = scrape_case_detail_html(detail_html)

                # Close the detail tab (like a human would)
                detail_page.close()

            except Exception as e:
                print(f"[WARN] Failed to scrape detail page for {case_number}: {e}")
                detail_data = {}
                # Try to close any opened tab
                try:
                    if 'detail_page' in dir() and detail_page and not detail_page.is_closed():
                        detail_page.close()
                except Exception:
                    pass

            # Build the record
            record: Dict[str, str] = {col: "" for col in CSV_COLUMNS}
            record["case_number"] = case_number
            record["filing_date"] = detail_data.get("filing_date") or row["filing_date"]
            record["case_type"] = detail_data.get("case_type") or row["case_type"]
            record["status"] = detail_data.get("status") or row["status"]
            record["judge_name"] = detail_data.get("judge_name") or row["judge_name"]
            record["location_division"] = detail_data.get("location_division", "")
            record["ucn"] = detail_data.get("ucn", "")
            record["plaintiff_name"] = detail_data.get("plaintiff_name", "")
            record["plaintiff_attorney"] = detail_data.get("plaintiff_attorney", "None")
            record["plaintiff_attorney_phone"] = detail_data.get("plaintiff_attorney_phone", "")
            record["defendant_name"] = detail_data.get("defendant_name", "")
            record["defendant_attorney"] = detail_data.get("defendant_attorney", "None")
            record["defendant_attorney_phone"] = detail_data.get("defendant_attorney_phone", "")
            record["case_outcome"] = detail_data.get("case_outcome", "")
            record["final_judgment_date"] = detail_data.get("final_judgment_date", "")
            record["writ_of_possession_issued"] = detail_data.get("writ_of_possession_issued", "No")
            record["writ_of_possession_issued_date"] = detail_data.get("writ_of_possession_issued_date", "")
            record["writ_of_possession_posted"] = detail_data.get("writ_of_possession_posted", "No")
            record["writ_of_possession_posted_date"] = detail_data.get("writ_of_possession_posted_date", "")
            record["writ_of_possession_status"] = detail_data.get("writ_of_possession_status", "Not Issued")
            record["days_from_filing_to_judgment"] = detail_data.get("days_from_filing_to_judgment", "")
            record["days_from_judgment_to_possession"] = detail_data.get("days_from_judgment_to_possession", "")
            record["total_documents_count"] = detail_data.get("total_documents_count", "0")
            record["public_pdf_count"] = detail_data.get("public_pdf_count", "0")
            record["non_public_document_count"] = detail_data.get("non_public_document_count", "0")
            record["vor_document_count"] = detail_data.get("vor_document_count", "0")
            record["most_recent_document_date"] = detail_data.get("most_recent_document_date", "")
            record["most_recent_document_description"] = detail_data.get("most_recent_document_description", "")
            record["complaint_filed_date"] = detail_data.get("complaint_filed_date", "")
            record["summons_issued_date"] = detail_data.get("summons_issued_date", "")
            record["offense_date"] = detail_data.get("offense_date", "")
            record["charge_description"] = detail_data.get("charge_description", "")
            record["disposition"] = detail_data.get("disposition", "")
            record["citation_number"] = detail_data.get("citation_number", "")
            record["date_scraped"] = datetime.now().isoformat()
            record["dob_from_table"] = row.get("dob_from_table", "")

            out_records.append(record)

        browser.close()

    return out_records


def write_chunk_csv(records: List[Dict[str, str]], date_label: str, output_dir: str) -> str:
    os.makedirs(output_dir, exist_ok=True)
    chunk_path = os.path.join(output_dir, f"evictions_{date_label}.csv")
    with open(chunk_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for rec in records:
            writer.writerow({col: rec.get(col, "") for col in CSV_COLUMNS})
    return chunk_path


def update_master_csv(records: List[Dict[str, str]], output_dir: str) -> str:
    os.makedirs(output_dir, exist_ok=True)
    master_path = os.path.join(output_dir, "evictions_master.csv")
    existing: Dict[str, Dict[str, str]] = {}

    if os.path.exists(master_path):
        with open(master_path, "r", newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                case_num = row.get("case_number")
                if case_num:
                    existing[case_num] = row

    for rec in records:
        case_num = rec.get("case_number")
        if case_num:
            existing[case_num] = rec

    all_rows = list(existing.values())
    all_rows.sort(key=lambda r: (r.get("filing_date") or "", r.get("case_number") or ""))

    with open(master_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for row in all_rows:
            writer.writerow({col: row.get(col, "") for col in CSV_COLUMNS})

    return master_path


def main():
    if len(sys.argv) != 2:
        print("Usage: python scrape_orange_evictions.py YYYY_MM_DD-YYYY_MM_DD")
        sys.exit(1)

    date_label = sys.argv[1]
    output_dir = os.path.join(os.path.dirname(__file__), "orange_eviction_output")

    records = scrape_range(date_label)
    if not records:
        print("[WARN] No records scraped, nothing to write.")
        return

    chunk_path = write_chunk_csv(records, date_label, output_dir)
    print(f"[INFO] Wrote {len(records)} rows to {chunk_path}")

    master_path = update_master_csv(records, output_dir)
    print(f"[INFO] Master CSV updated at {master_path} with {len(records)} cases in this run.")


if __name__ == "__main__":
    main()

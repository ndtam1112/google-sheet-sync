import argparse
import csv
import hashlib
import json
import os
import re
import sys
import time
from collections import OrderedDict
from io import StringIO
from pathlib import Path
from typing import Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlparse
from urllib.request import urlopen

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

try:
    import gspread
except ImportError:
    gspread = None


ROOT_DIR = Path(__file__).resolve().parent
STATE_FILE = ROOT_DIR / ".sync_state.json"

TAB_CONFIGS = {
    "pl03_1": {
        "target_gid_key": "target_pl03_1_gid",
        "headers": [
            "chi_nhanh_id",
            "lanh_dao_id",
            "phuong_id",
            "ten_dvhc",
            "can_nhap_csdl",
            "da_doi_soat_va_cap_nhat_csdl",
        ],
    },
    "nhieu_tieu_chi": {
        "target_gid_key": "target_nhieu_tieu_chi_gid",
        "headers": [
            "ten_chi_nhanh",
            "lanh_dao_phu_trach",
            "phuong_id",
            "ten_dvhc",
            "phai_hoan_thien",
            "du_3_tieu_chi",
            "chua_hoan_thien",
        ],
    },
}


def load_local_env_file(env_path: Path) -> None:
    if not env_path.exists():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def parse_sheet_reference(url: str) -> tuple[str, str]:
    match = re.search(r"/spreadsheets/d/([a-zA-Z0-9-_]+)", url)
    if not match:
        raise RuntimeError(f"URL Google Sheet khong hop le: {url}")

    spreadsheet_id = match.group(1)
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    gid = query.get("gid", [""])[0]

    if not gid and parsed.fragment:
        fragment_query = parse_qs(parsed.fragment)
        gid = fragment_query.get("gid", [""])[0]
        if not gid and parsed.fragment.startswith("gid="):
            gid = parsed.fragment.split("=", 1)[1]

    if not gid:
        raise RuntimeError(f"URL Google Sheet thieu gid: {url}")

    return spreadsheet_id, gid


def resolve_sheet_config(
    url_env_key: str,
    id_env_key: str,
    gid_env_key: str,
) -> tuple[str, str]:
    sheet_url = os.getenv(url_env_key, "").strip()
    if sheet_url:
        return parse_sheet_reference(sheet_url)
    return (
        os.getenv(id_env_key, "").strip(),
        os.getenv(gid_env_key, "").strip(),
    )


def load_settings() -> dict:
    env_path = ROOT_DIR / ".env"
    if load_dotenv is not None:
        load_dotenv(env_path)
    else:
        load_local_env_file(env_path)
    source_spreadsheet_id, source_gid = resolve_sheet_config(
        "SOURCE_SHEET_URL",
        "SOURCE_SPREADSHEET_ID",
        "SOURCE_GID",
    )
    target_spreadsheet_id, target_pl03_1_gid = resolve_sheet_config(
        "TARGET_PL03_1_URL",
        "TARGET_SPREADSHEET_ID",
        "TARGET_PL03_1_GID",
    )
    target_spreadsheet_id_from_nhieu_tieu_chi, target_nhieu_tieu_chi_gid = resolve_sheet_config(
        "TARGET_NHIEU_TIEU_CHI_URL",
        "TARGET_SPREADSHEET_ID",
        "TARGET_NHIEU_TIEU_CHI_GID",
    )

    if (
        target_spreadsheet_id
        and target_spreadsheet_id_from_nhieu_tieu_chi
        and target_spreadsheet_id != target_spreadsheet_id_from_nhieu_tieu_chi
    ):
        raise RuntimeError(
            "TARGET_PL03_1_URL va TARGET_NHIEU_TIEU_CHI_URL phai tro cung 1 spreadsheet dich"
        )

    return {
        "source_spreadsheet_id": source_spreadsheet_id,
        "source_gid": source_gid,
        "target_spreadsheet_id": target_spreadsheet_id or target_spreadsheet_id_from_nhieu_tieu_chi,
        "target_pl03_1_gid": target_pl03_1_gid,
        "target_nhieu_tieu_chi_gid": target_nhieu_tieu_chi_gid,
        "service_account_file": os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "").strip(),
    }


def build_export_url(spreadsheet_id: str, gid: str) -> str:
    return (
        f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/export"
        f"?format=csv&gid={gid}"
    )


def fetch_csv_text(spreadsheet_id: str, gid: str) -> str:
    url = build_export_url(spreadsheet_id, gid)
    try:
        with urlopen(url, timeout=30) as response:
            content_type = response.headers.get_content_charset() or "utf-8"
            return response.read().decode(content_type, errors="replace")
    except HTTPError as exc:
        raise RuntimeError(f"Khong doc duoc CSV tu Google Sheets: HTTP {exc.code}") from exc
    except URLError as exc:
        raise RuntimeError(f"Khong ket noi duoc Google Sheets: {exc.reason}") from exc


def parse_csv_rows(csv_text: str) -> list[list[str]]:
    reader = csv.reader(StringIO(csv_text))
    return [row for row in reader]


def normalize_text(value: str) -> str:
    return " ".join(value.replace("\xa0", " ").strip().split())


def normalize_cell(value: str) -> str:
    return value.replace("\xa0", " ").strip()


def parse_int_string(value: str) -> str:
    value = normalize_text(value).replace(",", "")
    if not value:
        return ""
    try:
        return str(int(float(value)))
    except ValueError:
        return ""


def parse_metric_cell(value: str) -> str:
    return normalize_cell(value)


def parse_numeric_cell_or_zero_on_text(value: str) -> str:
    normalized = normalize_cell(value)
    if not normalized:
        return "0"
    if parse_int_string(normalized):
        return normalized
    return "0"


def looks_like_label(value: str) -> bool:
    normalized = normalize_text(value)
    if not normalized:
        return False
    if parse_int_string(normalized):
        return False

    upper = normalized.upper()
    blocked_tokens = [
        "BIEU MAU",
        "BIỂU MẪU",
        "TÊN CHI NHÁNH",
        "TÊN PHƯỜNG/XÃ",
        "LÃNH ĐẠO PHỤ TRÁCH",
        "NHIỆM VỤ",
        "TỔNG 126",
        "TONG 126",
        "BIỂU 1",
    ]
    return not any(token in upper for token in blocked_tokens)


def is_total_marker(value: str) -> bool:
    lowered = normalize_text(value).lower()
    return lowered in {"tong", "tong:", "tổng", "tổng:"} or lowered.startswith("tong ")


def is_data_row(row: list[str]) -> bool:
    if len(row) < 4:
        return False

    stt = normalize_text(row[2])
    ten_dvhc = normalize_text(row[3])

    if not stt or is_total_marker(stt):
        return False
    if not stt.isdigit():
        return False
    if not ten_dvhc:
        return False
    if parse_int_string(ten_dvhc):
        return False

    return True


def extract_source_records(rows: Iterable[list[str]]) -> list[dict]:
    branch_ids: OrderedDict[str, int] = OrderedDict()
    leader_ids: OrderedDict[str, int] = OrderedDict()
    current_branch = ""
    current_leader = ""
    records: list[dict] = []

    for raw_row in rows:
        row = list(raw_row) + [""] * max(0, 13 - len(raw_row))
        branch_name = normalize_text(row[0])
        leader_name = normalize_text(row[1])
        data_row = is_data_row(row)

        if not branch_name and data_row and looks_like_label(leader_name):
            branch_name = normalize_text(row[3])

        if looks_like_label(branch_name):
            current_branch = branch_name
        if looks_like_label(leader_name):
            current_leader = leader_name

        if not data_row:
            continue
        if not current_branch or not current_leader:
            continue

        if current_branch not in branch_ids:
            branch_ids[current_branch] = len(branch_ids) + 1
        if current_leader not in leader_ids:
            leader_ids[current_leader] = len(leader_ids) + 1

        records.append(
            {
                "chi_nhanh_id": str(branch_ids[current_branch]),
                "lanh_dao_id": str(leader_ids[current_leader]),
                "phuong_id": parse_int_string(row[2]),
                "ten_dvhc": normalize_text(row[3]),
                "can_nhap_csdl": parse_metric_cell(row[4]),
                "da_doi_soat_va_cap_nhat_csdl": parse_numeric_cell_or_zero_on_text(row[5]),
                "phai_hoan_thien": parse_metric_cell(row[7]),
                "du_3_tieu_chi": parse_metric_cell(row[8]),
                "chua_hoan_thien": parse_metric_cell(row[10]),
            }
        )

    return records


def load_source_records(settings: dict) -> list[dict]:
    csv_text = fetch_csv_text(
        settings["source_spreadsheet_id"],
        settings["source_gid"],
    )
    return extract_source_records(parse_csv_rows(csv_text))


def build_payloads(records: list[dict]) -> dict[str, list[list[str]]]:
    return {
        "pl03_1": [
            [
                record["chi_nhanh_id"],
                record["lanh_dao_id"],
                record["phuong_id"],
                record["ten_dvhc"],
                record["can_nhap_csdl"],
                record["da_doi_soat_va_cap_nhat_csdl"],
            ]
            for record in records
        ],
        "nhieu_tieu_chi": [
            [
                record["chi_nhanh_id"],
                record["lanh_dao_id"],
                record["phuong_id"],
                record["ten_dvhc"],
                record["phai_hoan_thien"],
                record["du_3_tieu_chi"],
                record["chua_hoan_thien"],
            ]
            for record in records
        ],
    }


def load_target_payload_from_public_csv(settings: dict, tab_name: str) -> list[list[str]]:
    gid = settings[TAB_CONFIGS[tab_name]["target_gid_key"]]
    csv_text = fetch_csv_text(settings["target_spreadsheet_id"], gid)
    rows = parse_csv_rows(csv_text)
    if not rows:
        return []
    return rows[1:]


def compute_payload_hash(payloads: dict[str, list[list[str]]]) -> str:
    digest = hashlib.sha256()
    digest.update(json.dumps(payloads, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    return digest.hexdigest()


def load_state() -> dict:
    if not STATE_FILE.exists():
        return {}
    return json.loads(STATE_FILE.read_text(encoding="utf-8"))


def save_state(state: dict) -> None:
    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def get_target_worksheet(settings: dict, tab_name: str):
    if gspread is None:
        raise RuntimeError(
            "Chua cai gspread. Hay chay: py -m pip install -r requirements.txt"
        )
    if not settings["service_account_file"]:
        raise RuntimeError("Thieu GOOGLE_SERVICE_ACCOUNT_FILE trong file .env")

    client = gspread.service_account(filename=settings["service_account_file"])
    spreadsheet = client.open_by_key(settings["target_spreadsheet_id"])
    target_gid = int(settings[TAB_CONFIGS[tab_name]["target_gid_key"]])

    for worksheet in spreadsheet.worksheets():
        if worksheet.id == target_gid:
            return worksheet

    raise RuntimeError(f"Khong tim thay worksheet '{tab_name}' co gid={target_gid}")


def push_rows_to_target(settings: dict, tab_name: str, rows: list[list[str]]) -> None:
    worksheet = get_target_worksheet(settings, tab_name)
    payload = [TAB_CONFIGS[tab_name]["headers"]] + rows
    worksheet.clear()
    worksheet.update("A1", payload, value_input_option="USER_ENTERED")


def validate_settings(settings: dict, require_target: bool) -> None:
    required_keys = [
        "source_spreadsheet_id",
        "source_gid",
        "target_spreadsheet_id",
        "target_pl03_1_gid",
        "target_nhieu_tieu_chi_gid",
    ]
    if require_target:
        required_keys.append("service_account_file")

    missing = [key for key in required_keys if not settings[key]]
    if missing:
        keys = ", ".join(missing)
        raise RuntimeError(f"Thieu cau hinh: {keys}")


def compare_rows(tab_name: str, source_rows: list[list[str]], target_rows: list[list[str]]) -> bool:
    if source_rows == target_rows:
        print(f"OK [{tab_name}]: {len(source_rows)} dong khop sheet dich hien tai.")
        return True

    print(f"Khong khop [{tab_name}].")
    print(f"  Nguon flatten: {len(source_rows)} dong")
    print(f"  Sheet dich: {len(target_rows)} dong")

    max_len = max(len(source_rows), len(target_rows))
    for index in range(max_len):
        left = source_rows[index] if index < len(source_rows) else None
        right = target_rows[index] if index < len(target_rows) else None
        if left != right:
            print(f"  Lech tai dong {index + 2}:")
            print(f"    flatten = {left}")
            print(f"    target  = {right}")
            break
    return False


def run_compare(settings: dict) -> int:
    validate_settings(settings, require_target=False)
    payloads = build_payloads(load_source_records(settings))
    all_match = True

    for tab_name, source_rows in payloads.items():
        target_rows = load_target_payload_from_public_csv(settings, tab_name)
        all_match = compare_rows(tab_name, source_rows, target_rows) and all_match

    return 0 if all_match else 1


def run_once(settings: dict, force: bool = False) -> int:
    validate_settings(settings, require_target=True)
    payloads = build_payloads(load_source_records(settings))
    payload_hash = compute_payload_hash(payloads)
    state = load_state()

    if not force and state.get("last_source_hash") == payload_hash:
        print("Khong co thay doi o sheet nguon. Bo qua.")
        return 0

    for tab_name, rows in payloads.items():
        push_rows_to_target(settings, tab_name, rows)

    save_state(
        {
            "last_source_hash": payload_hash,
            "last_synced_at": int(time.time()),
            "row_count": len(payloads["pl03_1"]),
            "synced_tabs": list(payloads.keys()),
        }
    )
    print(
        "Da dong bo "
        f"{len(payloads['pl03_1'])} dong sang 2 tab dich: pl03_1, nhieu_tieu_chi."
    )
    return 0


def run_watch(settings: dict, interval_seconds: int) -> int:
    print(f"Dang watch sheet nguon moi {interval_seconds} giay...")
    while True:
        try:
            run_once(settings)
        except Exception as exc:
            print(f"Loi dong bo: {exc}", file=sys.stderr)
        time.sleep(interval_seconds)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Dong bo tab CNVP tu file nguon sang 2 tab dich pl03_1 va nhieu_tieu_chi."
    )
    parser.add_argument(
        "--compare",
        action="store_true",
        help="So sanh ket qua transform voi 2 tab dich hien tai (chi doc, khong ghi).",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Dong bo mot lan neu phat hien du lieu nguon thay doi.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Dong bo va ghi lai du du lieu nguon khong doi.",
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        help="Theo doi va dong bo lap lai theo chu ky.",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=300,
        help="So giay giua moi lan kiem tra khi chay --watch. Mac dinh: 300.",
    )
    return parser


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    parser = build_parser()
    args = parser.parse_args()
    settings = load_settings()

    if args.compare:
        return run_compare(settings)
    if args.watch:
        return run_watch(settings, args.interval)
    if args.once or args.force:
        return run_once(settings, force=args.force)

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

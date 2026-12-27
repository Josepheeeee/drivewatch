"""Deterministic synthetic QA image index. No images or external files are opened."""

import csv
import io
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from datetime import date, timedelta
from difflib import SequenceMatcher
from functools import cache

from processlab.monitor import _records

MAX_WINDOW_DAYS = 31
MAX_DRIVE_ID = 64
MAX_KEYWORD = 128
TEXT_PATTERN = r"^[^\x00-\x1f\x7f-\x9f]*$"
_FAULTS = {
    "E01": ("读取异常", "read"),
    "E02": ("表面划痕", "scratch"),
    "E03": ("接口异常", "interface"),
}
FAULT_KEYWORDS = (
    *_FAULTS, *(v for words in _FAULTS.values() for v in words), "划痕", "读取", "接口",
)


def _samples() -> Iterable[tuple[str, str, str]]:
    # The request list is independent of the archive so missing images remain visible.
    for number, code in ((1, "E01"), (2, "E02"), (3, "E03"), (4, "E01"), (1001, "E02")):
        yield f"HD-{number:04d}", "2026-04-01", code
    for number, code in ((639, "E03"), (640, "E02"), (3588, "E03"), (3627, "E01")):
        yield f"HD-{number:04d}", "2026-05-29", code
    # Include the 12-window history at opening and every subsequent Fail.
    # Explicit None keeps the image catalog independent of user-supplied CSVs.
    for tick in range(-11, 49):
        for line in ("L01", "L02"):
            window = _records(tick, line, None)
            for unit in window["units"]:
                if unit["fault"]:
                    yield unit["id"], window["as_of"][:10], unit["fault"].split()[0]


@cache
def _request_log() -> tuple[tuple[str, str, str], ...]:
    return tuple(_samples())


def generate_archive() -> list[dict]:
    """Create fresh synthetic index rows, including late/early capture and SN drift."""
    rows = []
    for drive, day, code in _request_log():
        if drive == "HD-0004":
            continue
        offset = {"HD-0002": 1, "HD-0640": -1}.get(drive, 0)
        captured = date.fromisoformat(day) + timedelta(days=offset)
        serial = "sn-hd3" if drive == "HD-0003" else drive
        label, token = _FAULTS[code]
        rows.append({
            "synthetic": True,
            "drive_id": serial,
            "date": captured.isoformat(),
            "fault_code": code,
            "fault": label,
            "filename": f"{serial}_{captured:%Y%m%d}_{code}_{token}.png",
        })
    return rows


def normalize_sn(value: str) -> str:
    """Collapse scanner spellings while keeping unrelated ID namespaces separate."""
    serial = unicodedata.normalize("NFKC", value).strip().upper()
    serial = re.sub(r"^(?:S/?N|SERIAL)[-_: ]*", "", serial)
    match = re.fullmatch(r"(?:HDD?[-_ ]?)?0*([0-9]+)", serial)
    if match:
        return "HD" + match[1]
    # Keep boundaries between numeric components (line, timestamp, drive).
    unit = re.fullmatch(r"SIM[-_ ]?L(\d{1,2})[-_ ]?(\d{8})[-_ ]?D(\d+)", serial)
    if unit:
        return f"SIM-L{int(unit[1])}-{unit[2]}-D{int(unit[3])}"
    serial = re.sub(r"(?<=\d)[-_ ]+(?=\d)", ":", serial)
    serial = re.sub(r"[-_ ]", "", serial)
    return re.sub(r"(?<!\d)0+(?=\d)", "", serial)


def _score(row: dict, keyword: str) -> float:
    """Only textual tokens can be approximate. Never blur digits across fault codes."""
    fields = (row["drive_id"], row["filename"], row["fault_code"], row.get("fault", ""))
    if not keyword or keyword == row["fault_code"].casefold():
        return 1.0
    if match := re.fullmatch(r"e[-_ ]?0*(\d+)", keyword):
        return 0.95 if f"E{int(match[1]):02d}" == row["fault_code"] else 0.0
    if any(keyword in field.casefold() for field in fields):
        return 1.0
    words = re.findall(r"[^\W_]+", " ".join(fields).casefold())
    words.append(row["filename"].casefold())
    digits = re.findall(r"\d+", keyword)
    return max((
        SequenceMatcher(None, keyword, word).ratio()
        for word in words
        if re.findall(r"\d+", word) == digits
    ), default=0.0)


def _result(row: dict, stage: str, confidence: float, evidence: str) -> dict:
    return {
        "matched_drive_id": row.get("drive_id"),
        "matched_date": row.get("date"),
        "filename": row.get("filename"),
        "fault_code": row.get("fault_code"),
        "match_stage": stage,
        "confidence": confidence,
        "evidence_reason": evidence,
    }


def _recover(
    drive: str, day: str, candidates: list[tuple[dict, float]], window: int
) -> dict:
    """Only compare within a normalized serial bucket. Never pick a different drive."""
    requested = date.fromisoformat(day)
    best = _result({}, "missing", 0.0, f"±{window} 天内无符合盘号和查询条件的图像")
    for row, score in candidates:
        delta = (date.fromisoformat(row["date"]) - requested).days
        if abs(delta) > window:
            continue
        reasons = []
        if row["drive_id"] != drive:
            reasons.append("盘号规范化一致")
        if delta:
            reasons.append(f"日期偏移 {delta:+d} 天")
        if score < 1:
            reasons.append(f"文件名或故障词相似度 {score:.2f}")
        # Confidence is a reproducible ranking heuristic, not a fitted probability.
        confidence = 1 - abs(delta) * 0.02 - (row["drive_id"] != drive) * 0.08
        confidence = round(confidence - (1 - score) * 0.25, 4)
        if confidence > best["confidence"]:
            best = _result(row, "fuzzy", confidence, "，".join(reasons))
    return best


def _validated(value: str, limit: int) -> str:
    if (
        not isinstance(value, str)
        or len(value) > limit
        or not re.fullmatch(TEXT_PATTERN, value)
    ):
        raise ValueError("盘号或关键词过长、类型错误或含控制字符")
    return value.strip()


def trace_images(
    drive_id: str = "",
    date_window_days: int = 1,
    keyword: str = "",
    *,
    pairs: Iterable[tuple[str, str]] | None = None,
    archive: Sequence[dict] | None = None,
) -> dict:
    """Return a JSON-ready audit. Explicit pairs use ISO dates and retain input order.

    Unfiltered and single-drive queries use the independent request log. Keyword-only
    searches report archive dates. Supplying an alternate index never changes the log.
    """
    if type(date_window_days) is not int or not 0 <= date_window_days <= MAX_WINDOW_DAYS:
        raise ValueError(f"日期窗口须为 0 至 {MAX_WINDOW_DAYS} 的整数")
    drive_id = _validated(drive_id, MAX_DRIVE_ID)
    keyword = _validated(keyword, MAX_KEYWORD)
    if drive_id and pairs is not None:
        raise ValueError("请分别使用单盘查询和批量盘号日期查询")
    rows = generate_archive() if archive is None else archive
    exact = {}
    candidates = defaultdict(list)
    matches = {}
    for row in sorted(rows, key=lambda r: (r["date"], r["filename"])):
        score = _score(row, keyword.casefold())
        key = (row["drive_id"], row["date"])
        if score == 1.0:
            exact.setdefault(key, row)
        if score >= 0.8:
            candidates[normalize_sn(row["drive_id"])].append((row, score))
            matches[key] = None

    if pairs is None:
        if drive_id:
            serial = normalize_sn(drive_id)
            pairs = [(drive_id, d) for sn, d, _ in _request_log() if normalize_sn(sn) == serial]
        elif keyword:
            pairs = matches.keys()
        else:
            pairs = [(sn, d) for sn, d, _ in _request_log()]
    records = []
    for sn, day in pairs:
        sn = _validated(sn, MAX_DRIVE_ID)
        if not sn:
            raise ValueError("盘号不能为空")
        day = date.fromisoformat(day).isoformat()
        if hit := exact.get((sn, day)):
            reason = "关键词精确匹配" if keyword else "盘号与日期精确匹配"
            result = _result(hit, "exact", 1.0, reason)
        else:
            result = _recover(sn, day, candidates.get(normalize_sn(sn), []), date_window_days)
        records.append({"drive_id": sn, "date": day, **result})
    if drive_id and not records:
        result = _result({}, "missing", 0.0, "未找到该盘号对应的追溯日期")
        records.append({"drive_id": drive_id, "date": None, **result})
    return audit_json(records, keyword=keyword, date_window_days=date_window_days)


def audit_json(records: list[dict], *, keyword: str = "", date_window_days: int = 1) -> dict:
    """Reconcile the JSON audit totals against the individual trace records."""
    stages = Counter(r["match_stage"] for r in records)
    return {
        "synthetic": True,
        "keyword": keyword,
        "date_window_days": date_window_days,
        "total_pairs": len(records),
        "exact_hits": stages["exact"],
        "fuzzy_recovered": stages["fuzzy"],
        "still_missing": stages["missing"],
        "records": records,
    }


def audit_csv(report: dict) -> str:
    """Repeat totals on each record, retaining a summary even for an empty query."""
    output = io.StringIO(newline="")
    totals = {key: value for key, value in report.items() if key != "records"}
    columns = (
        *totals, "drive_id", "date", "matched_drive_id", "matched_date", "filename",
        "fault_code", "match_stage", "confidence", "evidence_reason",
    )
    writer = csv.DictWriter(output, fieldnames=columns)
    writer.writeheader()
    for record in report["records"] or [{}]:
        cells = {**totals, **record}
        for key, value in cells.items():
            if isinstance(value, str) and value.lstrip().startswith(("=", "@", "-", "+")):
                cells[key] = "'" + value
        writer.writerow(cells)
    return output.getvalue()

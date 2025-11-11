import re
import json
import time
import datetime as dt
from typing import Any, Dict, List, Optional

import requests


MONTHS = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "SEPT": 9, "OCT": 10, "NOV": 11, "DEC": 12
}


def _safe_get(d: Dict, *keys, default=None):
    cur = d or {}
    for k in keys:
        if not isinstance(cur, dict):
            return default
        cur = cur.get(k)
    return cur if cur is not None else default


def _as_text_list_from_boxes(pred: Dict[str, Any]) -> List[str]:
    boxes = _safe_get(pred, "layout", "all_boxes", default=[]) or []
    out = []
    for b in boxes:
        t = (b.get("text") or "").strip()
        if t:
            out.append(t)
    return out


def _find_likely_mrz_lines(pred: Dict[str, Any]) -> List[str]:
    """
    MRZ 후보 라인 탐색(라인 병합 방지):
    - full_text_ocr에서 정규식으로 'P<'로 시작하는 조각과 '<'가 많은 조각을 각각 별도로 수집
    - all_boxes 텍스트에서도 같은 기준으로 수집
    - 각 후보는 공백을 제거하되, 서로 붙여서 병합하지 않음
    """
    candidates: List[str] = []

    # 1) full_text_ocr에서 추출
    ft = (_safe_get(pred, "full_text_ocr", default="") or "")
    if ft:
        # line1 후보: 'P<'로 시작하는 20~60자 구간
        for m in re.finditer(r"P<[A-Z0-9<]{15,60}", ft.upper()):
            seg = m.group(0).replace(" ", "")
            if len(seg) >= 20:
                candidates.append(seg)

        # line2 후보: '<'가 많은 25~60자 구간
        for m in re.finditer(r"[A-Z0-9<]{25,60}", ft.upper()):
            seg = m.group(0).replace(" ", "")
            if seg.count("<") >= 3:
                candidates.append(seg)

    # 2) all_boxes에서 추출
    for t in _as_text_list_from_boxes(pred):
        s = (t or "").upper().replace(" ", "")
        if s.startswith("P<") and len(s) >= 20:
            candidates.append(s)
        elif len(s) >= 25 and s.count("<") >= 3:
            candidates.append(s)

    # 정제: 중복 제거 + 점수화( '<' 비율 + 'P<' 우선 + 길이 )로 정렬
    uniq: List[str] = []
    for x in candidates:
        if x not in uniq:
            uniq.append(x)

    def _score(s: str) -> float:
        lt_ratio = s.count("<") / max(1, len(s))
        p_bonus = 0.2 if s.startswith("P<") else 0.0
        length_bonus = min(len(s), 60) / 100.0
        return lt_ratio + p_bonus + length_bonus

    uniq.sort(key=_score, reverse=True)

    # 상위 4개까지만 반환(라인1/2 조합은 _parse_mrz에서 결정)
    return uniq[:4]


def _nationality_long_from_code(code: Optional[str]) -> Optional[str]:
    if not code:
        return None
    code = code.upper()
    MAP = {
        "GBR": "United Kingdom",
        "USA": "United States",
        "CAN": "Canada",
        "FRA": "France",
        "DEU": "Germany",
        "ESP": "Spain",
        "ITA": "Italy",
        "AUS": "Australia",
        "NZL": "New Zealand",
        "KOR": "Korea, Republic of",
        "JPN": "Japan",
        "THA": "Thailand",
        # 필요시 확장
    }
    return MAP.get(code)


def _parse_mrz(passport_lines: List[str]) -> Dict[str, Optional[str]]:
    """
    MRZ 두 줄에서 핵심 필드 파싱.
    - 라인1 예: P<GBRYORK<<MAURICE<<<<<<<<<<<<<<<<<<<<<<<<<<
    - 라인2 예: 8579523652GBR7407295M2010186<<<<<<<<<<<<<<04
    """
    # 라인 선택: 'P<'로 시작하는 것을 line1 우선, 그 외는 line2 후보
    mrz1_candidates = [s for s in (passport_lines or []) if s.upper().startswith("P<")]
    other_candidates = [s for s in (passport_lines or []) if not s.upper().startswith("P<")]

    mrz1 = mrz1_candidates[0] if mrz1_candidates else (passport_lines[0] if passport_lines else None)
    mrz2 = None
    # mrz2는 mrz1이 아닌 것 중에서 '<' 비율이 높은 것 우선
    if other_candidates:
        mrz2 = sorted(other_candidates, key=lambda s: s.count("<") / max(1, len(s)), reverse=True)[0]
    elif passport_lines and len(passport_lines) >= 2:
        mrz2 = passport_lines[1]

    out = {
        "mrz_line1": mrz1,
        "mrz_line2": mrz2,
        "passport_number": None,
        "nationality_code": None,
        "surname": None,
        "given_names": None,
        "sex": None,
        "date_of_birth": None,
        "date_of_issue": None,   # MRZ에는 없음
        "date_of_expiry": None,
        "nationality_long": None,
    }

    # Line1 파싱: 'P<' + 3글자 발급국 + 'SURNAME<<GIVEN...'
    if mrz1 and mrz1.upper().startswith("P<"):
        body = mrz1[2:]  # 발급국 포함 상태
        if len(body) >= 4:
            issuing_and_name = body
            issuing = issuing_and_name[:3]  # 미사용(발급국)
            name_part = issuing_and_name[3:]  # 실제 이름 영역
        else:
            name_part = body
        parts = (name_part or "").split("<<", 1)
        if len(parts) == 2:
            sur = parts[0].replace("<", "").strip() or None
            giv = parts[1].replace("<", " ").strip() or None
            out["surname"] = sur
            out["given_names"] = ' '.join(giv.split()) if giv else None

    # Line2 파싱
    if mrz2:
        s = re.sub(r"[^A-Z0-9<]", "", mrz2.upper())
        L = len(s)
        # 여권번호 0:9
        if L >= 9:
            out["passport_number"] = s[0:9].replace("<", "") or None
        # 국적코드 10:13
        if L >= 13:
            out["nationality_code"] = s[10:13].replace("<", "") or None

        def _yyymmdd_to_iso(val: str) -> Optional[str]:
            if not re.fullmatch(r"\d{6}", val or ""):
                return None
            yy = int(val[0:2]); mm = int(val[2:4]); dd = int(val[4:6])
            century = 1900 if yy >= 50 else 2000
            try:
                return dt.date(century + yy, mm, dd).isoformat()
            except Exception:
                return None

        # 생년 13:19, 성 20, 만료 21:27
        if L >= 19:
            out["date_of_birth"] = _yyymmdd_to_iso(s[13:19])
        if L >= 21:
            sex_char = s[20:21]
            out["sex"] = sex_char if sex_char in ("M", "F", "X") else None
        if L >= 27:
            out["date_of_expiry"] = _yyymmdd_to_iso(s[21:27])

    # nationality_long은 코드 기반 매핑 우선
    if out.get("nationality_code"):
        out["nationality_long"] = _nationality_long_from_code(out["nationality_code"])

    return out


def _parse_date_human(text: str) -> Optional[str]:
    """
    Accepts forms like '12 MAY 2002', '15 APR 2012', 'November 03, 2025', 'Oct 29, 2025' → 'YYYY-MM-DD'
    """
    T = (text or "").upper()
    # Normalize commas
    T = T.replace(",", " ")
    # 1) Try patterns with month name in words first (e.g., NOVEMBER 03 2025)
    m = re.search(r"\b(\d{1,2})\s+([A-Z]{3,9})\s+(\d{4})\b", T)
    if not m:
        # Also allow 'Month DD YYYY' order where month comes first
        m2 = re.search(r"\b([A-Z]{3,9})\s+(\d{1,2})\s+(\d{4})\b", T)
        if m2:
            d = int(m2.group(2))
            mon_key = m2.group(1)[:3]
            y = int(m2.group(3))
        else:
            # Also allow 'Month DD, YYYY'
            m3 = re.search(r"\b([A-Z]{3,9})\s+(\d{1,2})\s*,\s*(\d{4})\b", T)
            if not m3:
                return None
            d = int(m3.group(2))
            mon_key = m3.group(1)[:3]
            y = int(m3.group(3))
    else:
        d = int(m.group(1))
        mon_key = m.group(2)[:3]
        y = int(m.group(3))
    mon = MONTHS.get(mon_key)
    if not mon:
        return None
    try:
        return dt.date(y, mon, d).isoformat()
    except Exception:
        return None


def _find_after_key(all_texts: List[str], key_regex: str) -> Optional[str]:
    """
    'Passport No', 'Date of Issue' 같은 키 다음에 나오는 값을 추정.
    """
    pat = re.compile(key_regex, re.I)
    for i, t in enumerate(all_texts):
        if pat.search(t):
            # 같은 줄에 값이 붙어있을 수도 있고, 다음/다다음 줄일 수도 있음
            # 같은 줄에서 키 다음 숫자/토큰을 먼저 시도
            tail = t[pat.search(t).end():].strip()
            if tail:
                # 숫자/문자 조합 그대로 반환
                return tail
            # 아니면 다음 줄에서 찾기
            for j in (i + 1, i + 2):
                if j < len(all_texts):
                    if all_texts[j].strip():
                        return all_texts[j].strip()
    return None


class SmartExtractor:
    def __init__(self, ollama_url: str = "http://localhost:11434",
                 model: str = "qwen2.5:7b",
                 retries: int = 2,
                 timeout: int = 30):
        self.ollama_url = ollama_url.rstrip("/")
        self.model = model
        self.retries = max(0, retries)
        self.timeout = timeout

    # ========== LLM backup ==========
    def llm_fill(self, prediction: Dict[str, Any], prompt: str) -> Dict[str, Any]:
        """
        Ollama가 안 떠있거나, 모델 에러가 나도 절대 예외로 죽지 않고 {}를 돌려준다.
        """
        url = f"{self.ollama_url}/api/generate"
        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": False
        }
        for _ in range(self.retries + 1):
            try:
                r = requests.post(url, json=payload, timeout=self.timeout)
                if r.status_code != 200:
                    time.sleep(0.8)
                    continue
                data = r.json()
                txt = (data.get("response") or "").strip()
                # JSON만 뽑기
                m = re.search(r"\{.*\}", txt, re.S)
                if not m:
                    return {}
                parsed = json.loads(m.group(0))
                return parsed if isinstance(parsed, dict) else {}
            except Exception:
                time.sleep(0.8)
        return {}

    # ========== Router ==========
    def extract(self, prediction: Dict[str, Any]) -> Dict[str, Any]:
        doc_type = _safe_get(prediction, "classification", "doc_type", default="unknown")
        if doc_type == "passport":
            return self._extract_passport(prediction)
        elif doc_type == "invoice":
            return self._extract_invoice(prediction)
        elif doc_type == "purchase_order":
            return self._extract_purchase_order(prediction)
        elif doc_type == "resume":
            return self._extract_resume(prediction)
        elif doc_type == "custom_form":
            return self._extract_custom_form(prediction)
        return {}

    # ========== Passport ==========
    def _extract_passport(self, pred: Dict[str, Any]) -> Dict[str, Any]:
        text = (_safe_get(pred, "full_text_ocr", default="") or "").strip()
        boxes_texts = _as_text_list_from_boxes(pred)

        # 1) MRZ 우선
        mrz_candidates = _find_likely_mrz_lines(pred)
        mrz = _parse_mrz(mrz_candidates)

        # 2) 키워드 보조 추출
        # 여권번호
        if not mrz["passport_number"]:
            # 'Passport No' 이후 숫자
            v = _find_after_key(boxes_texts + [text], r"passport\s*no\.?")
            if v:
                m = re.search(r"[A-Z0-9]{5,}", v.replace(" ", ""))
                if m:
                    mrz["passport_number"] = m.group(0)

        # 성별
        if not mrz["sex"]:
            m = re.search(r"\bSex\b[:/ ]*\b([MF])\b", text, re.I)
            if m:
                mrz["sex"] = m.group(1).upper()

        # 발급일/만료일
        if not mrz.get("date_of_issue"):
            v = _find_after_key(boxes_texts + [text], r"(date\s*of\s*issue|issued)")
            if v:
                iso = _parse_date_human(v.upper())
                if iso:
                    mrz["date_of_issue"] = iso
        if not mrz["date_of_expiry"]:
            v = _find_after_key(boxes_texts + [text], r"(date\s*of\s*expiry|expiry\s*date|expires)")
            if v:
                iso = _parse_date_human(v.upper())
                if iso:
                    mrz["date_of_expiry"] = iso

        # --- smart_extractor.py : inside SmartExtractor._extract_passport() ---

        # 발급일/만료일 (기존 로직)
        if not mrz.get("date_of_issue"):
            v = _find_after_key(boxes_texts + [text], r"(date\s*of\s*issue|issued)")
            if v:
                iso = _parse_date_human(v.upper())
                if iso:
                    mrz["date_of_issue"] = iso
        if not mrz["date_of_expiry"]:
            v = _find_after_key(boxes_texts + [text], r"(date\s*of\s*expiry|expiry\s*date|expires)")
            if v:
                iso = _parse_date_human(v.upper())
                if iso:
                    mrz["date_of_expiry"] = iso

        # Fallback for date_of_issue: scan all human dates and infer
        if not mrz.get("date_of_issue"):
            # 수집 대상 텍스트
            T = (text + " " + " ".join(boxes_texts)).upper()
            # '01 MAY 2024' 유사 패턴 모두 찾기
            raw_dates = re.findall(r"\b(\d{1,2}\s+[A-Z]{3,5}\s+\d{4})\b", T)
            # ISO 변환 + 중복 제거(순서 유지)
            seen = set()
            iso_dates = []
            for d in raw_dates:
                iso = _parse_date_human(d)
                if iso and iso not in seen:
                    seen.add(iso)
                    iso_dates.append(iso)

            exp = mrz.get("date_of_expiry")
            dob = mrz.get("date_of_birth")

            # 1순위: DOB < 후보 < Expiry
            cand = [d for d in iso_dates
                    if (not dob or d > dob) and (not exp or d < exp)]
            # 2순위: Expiry 이전 & Expiry와 다른 날짜
            if not cand and exp:
                cand = [d for d in iso_dates if d != exp and d < exp]

            if cand:
                # 관례상 issue는 만료일보다 이른 '가장 최근' 날짜가 자연스러움
                cand.sort()
                mrz["date_of_issue"] = cand[-1]

        # 국적 풀네임(가능하면)
        # 기존 코드 삭제: _parse_mrz에서 nationality_long을 처리함

        # 최종 스키마 키에 맞춰 반환
        return {
            "passport_number": mrz.get("passport_number"),
            "surname": mrz.get("surname"),
            "given_names": mrz.get("given_names"),
            "nationality_code": mrz.get("nationality_code"),
            "nationality_long": mrz.get("nationality_long"),
            "sex": mrz.get("sex"),
            "date_of_birth": mrz.get("date_of_birth"),
            "date_of_issue": mrz.get("date_of_issue"),
            "date_of_expiry": mrz.get("date_of_expiry"),
            "mrz_line1": mrz.get("mrz_line1"),
            "mrz_line2": mrz.get("mrz_line2"),
        }

    # ========== 이하 타입들은 지금 스키마 필수칸 채우는 최소 구현 (필요시 확장) ==========
    def _extract_invoice(self, pred: Dict[str, Any]) -> Dict[str, Any]:
        # 하드 룰 없이 LLM 보강에 맡기는 경우 최소 스캐폴드만(빈 dict) 반환
        return {}

    def _extract_purchase_order(self, pred: Dict[str, Any]) -> Dict[str, Any]:
        """
        Heuristic extractor for Purchase Orders (rule-first, LLM-backfill later).
        Handles:
          - PO number variants: "PO-YYYY-XXXX", "PO No.: PO-YYYY-XXXX", "PO No.: YYYY-XXXX"
          - Dates like "October 29, 2025" or "November 03, 2025"
          - Buyer/Vendor names, addresses, and 13-digit Tax IDs
          - Line items: description, quantity, unit, unit_price, total
          - Totals: subtotal, VAT, grand total; service_total, WHT(3% of service), net_payable
        """
        text = (_safe_get(pred, "full_text_ocr", default="") or "")
        boxes = _as_text_list_from_boxes(pred)
        T = (" ".join(boxes) + " " + text).replace("\n", " ")
        T = re.sub(r"\s+", " ", T).strip()

        def _money_to_float(s: Optional[str]) -> Optional[float]:
            if not s:
                return None
            try:
                return float(s.replace(",", ""))
            except Exception:
                return None

        # --- PO Number ---
        po_number = None
        # direct PO-####-####
        m = re.search(r"\bPO\s*[-.]?\s*(\d{4})[-](\d{4})\b", T, flags=re.I)
        if m:
            po_number = f"PO-{m.group(1)}-{m.group(2)}"
        else:
            # formats like "PO No.: YYYY-XXXX"
            m2 = re.search(r"PO\s*NO\.?\s*[:.]?\s*(\d{4}[-]\d{4})\b", T, flags=re.I)
            if m2:
                po_number = f"PO-{m2.group(1)}"

        # --- Project number ---
        project_number = None
        m = re.search(r"\bPROJ[-\s]?[-:]?\s*(\d{4}[-]\d{5})\b", T, flags=re.I)
        if m:
            project_number = f"PROJ-{m.group(1).split('-')[1]}-{m.group(1).split('-')[2]}" if m.group(1).count('-')==2 else f"PROJ-{m.group(1)}"
        else:
            m2 = re.search(r"\bPROJECT\s*NO\.?\s*[:.]?\s*(PROJ[-]\d{4}[-]\d{5})\b", T, flags=re.I)
            if m2:
                project_number = m2.group(1)

        # --- Dates ---
        po_date_str = None
        po_date_iso = None
        # prefer explicit labels
        md = re.search(r"(PURCHASE\s*ORDER\s*DATE|DATE)\s*[:.]\s*([A-Z]{3,9}\s+\d{1,2}\s*,?\s*\d{4})", T, flags=re.I)
        if md:
            po_date_str = md.group(2)
            po_date_iso = _parse_date_human(po_date_str)
        # delivery date (best-effort; shows up as natural text sometimes)
        delivery_date_str = None
        md2 = re.search(r"(DELIVERY\s*DATE)\s*[:.]\s*([A-Z]{3,9}\s+\d{1,2}\s*,?\s*\d{4})", T, flags=re.I)
        if md2:
            delivery_date_str = md2.group(2)

        # --- Buyer/Vendor, Address, Tax IDs ---
        buyer = {"name": None, "address": None, "tax_id": None}
        vendor = {"name": None, "address": None, "tax_id": None}

        # Names
        mb = re.search(r"BUYER\s*:\s*(.+?)\s+VENDOR\s*:\s*(.+?)\s+ADDRESS\s*:", T, flags=re.I)
        if mb:
            buyer["name"] = mb.group(1).strip(" .,")
            vendor["name"] = mb.group(2).strip(" .,")
        else:
            # fallback: take after each label independently
            mb2 = re.search(r"BUYER\s*:\s*([^:]+?)(?=\s+ADDRESS\s*:|\s+VENDOR\s*:|$)", T, flags=re.I)
            if mb2:
                buyer["name"] = mb2.group(1).strip(" .,")
            mv2 = re.search(r"VENDOR\s*:\s*([^:]+?)(?=\s+ADDRESS\s*:|\s+BUYER\s*:|$)", T, flags=re.I)
            if mv2:
                vendor["name"] = mv2.group(1).strip(" .,")

        # Addresses — first occurrence after Buyer is buyer address, second is vendor address
        # Use a non-capturing group inside the lookahead so findall returns only the address group
        addr_matches = re.findall(r"ADDRESS\s*:\s*([^:]+?)(?=\s+(?:ADDRESS|TAX\s*ID)\s*:|$)", T, flags=re.I)
        # Normalize/strip each captured address
        addrs = [m.strip(" .,") for m in addr_matches]
        if addrs:
            if len(addrs) >= 1:
                buyer["address"] = addrs[0]
            if len(addrs) >= 2:
                vendor["address"] = addrs[1]

        # Tax IDs — assume 13-digit Thai tax ids
        tax_ids = re.findall(r"TAX\s*ID\s*:\s*(\d{10,13})", T, flags=re.I)
        if tax_ids:
            if len(tax_ids) >= 1:
                buyer["tax_id"] = tax_ids[0]
            if len(tax_ids) >= 2:
                vendor["tax_id"] = tax_ids[1]

        # --- Monetary totals ---
        subtotal = _money_to_float(next((x for x in re.findall(r"SUBTOTAL\s+([\d,]+\.\d{2})", T, flags=re.I)), None))
        vat_amount = _money_to_float(next((x for x in re.findall(r"VAT\s*\d+%\s+([\d,]+\.\d{2})", T, flags=re.I)), None))
        grand_total = _money_to_float(next((x for x in re.findall(r"GRAND\s*TOTAL\s+([\d,]+\.\d{2})", T, flags=re.I)), None))

        # --- Items ---
        items: List[Dict[str, Any]] = []
        # Try to capture rows of the form: <desc> <qty> <unit> <unit_price> <total>
        for m in re.finditer(r"(?P<desc>[A-Z0-9&()\-\s]+?)\s+(?P<qty>\d+)\s+(?P<unit>Unit\(s\)|Service|Set)\s+(?P<unit_price>[\d,]+\.\d{2})\s+(?P<total>[\d,]+\.\d{2})", T, flags=re.I):
            desc = " ".join(m.group("desc").split()).strip()
            qty = int(m.group("qty"))
            unit = m.group("unit").strip()
            up = _money_to_float(m.group("unit_price")) or 0.0
            tot = _money_to_float(m.group("total")) or 0.0
            itype = "service" if ("SERVICE" in unit.upper() or "SERVICE" in desc.upper()) else "hardware"
            items.append({
                "name": desc,
                "quantity": qty,
                "unit": unit,
                "unit_price": up,
                "total": tot,
                "type": itype
            })

        # Compute service_total, WHT (3% on service), net_payable
        service_total = sum((it.get("total") or 0.0) for it in items if it.get("type") == "service") or None
        wht_amount = None
        net_payable = None
        if service_total is not None:
            wht_amount = round(service_total * 0.03, 2)
        if grand_total is not None and wht_amount is not None:
            net_payable = round(grand_total - wht_amount, 2)

        # Build result
        return {
            "po_number": po_number,
            "po_date": po_date_iso,
            "po_date_str": po_date_str,
            "delivery_date_str": delivery_date_str,
            "project_number": project_number,
            "project_name": _find_after_key(boxes + [text], r"(reference|project|subject)") or None,
            "buyer": buyer,
            "vendor": vendor,
            "items": items,
            "subtotal": subtotal,
            "vat_amount": vat_amount,
            "grand_total": grand_total,
            "grand_total_en_str": None,  # converter can fill words if available
            "service_total": service_total,
            "wht_amount": wht_amount,
            "net_payable": net_payable,
            "approver_name": None,
            "approver_title": None,
        }

    def _extract_resume(self, pred: Dict[str, Any]) -> Dict[str, Any]:
        return {}

    def _extract_custom_form(self, pred: Dict[str, Any]) -> Dict[str, Any]:
        return {}
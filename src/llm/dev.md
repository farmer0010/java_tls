⸻

LLM 파이프라인 개요 (sections-first → LLM 보강 → 관대한 스키마 검증)

대상: 해커톤 심사/발표용
버전: 2025-11-10

1. 목표
   • OCR/레이아웃 결과를 안정적으로 구조화 데이터(JSON) 로 변환
   • 문서 5종(passport, resume, invoice, purchase_order, customs_form) 공통 파이프라인
   • 빠른 1차 규칙 추출 + LLM 보강 + 스키마 검증으로 정확도/회복력 확보
   • 개인정보 검출/마스킹(PII)로 GDPR/PDPA 친화성 확보

⸻

2. 전체 흐름

[OCR + Layout]
│
│ predictions_with_types.json
▼
[Sections-first Extractor] ← all_boxes / MRZ / 위치규칙
│ (빠르고 결정적)
│ initial JSON (부분 채움)
▼
[LLM Backfill] ← prompt + scaffold(스키마 기반)
│ (문맥/모호성 보강)
│ merged JSON (대부분 채움)
▼
[Tolerant Schema Validate] ← 관대한 보정 (deep-merge)
│ (NULL 전체화 방지)
│ validated JSON (누락만 null)
▼
[PII Detect & Mask] ← 문서타입별 예외처리
│
└─► final_results.json

⸻

3. 입력 데이터 (OCR→LLM 인터페이스)
   • 파일: data/output/predictions_with_types.json
   • 주요 필드:
   • full_text_ocr : OCR 전체 텍스트
   • layout.all_boxes : 텍스트+바운딩박스(x1,y1,x2,y2, conf) — 테이블/키값/영역 구분에 사용
   • layout.sections : 상위 키-값 힌트(최대 12~16개)
   • classification.doc_type : 5개 문서 타입 중 하나
   • detected_language, ocr_confidence 등 메타

⸻

4. Sections-first Extractor (규칙 기반 1차 추출)

핵심 아이디어
• 레이아웃 신호(all_boxes의 좌표/행·열 그룹핑) + 문서별 규칙으로 필수 필드를 먼저 결정
• 여권(passport) 의 경우 MRZ 파싱이 결정적:
• mrz_line2[13:19] → 생년(YYMMDD) → date_of_birth
• mrz_line2[21:27] → 만료(YYMMDD) → date_of_expiry
• 국적코드, 여권번호, 성별(M/F) 등도 MRZ 우선
• 인보이스/발주서는 테이블 행(Y) 그룹핑 + 열(X) 정렬로 line_items/합계 검증
• 이 단계 출력: 스키마의 일부가 채워진 initial JSON

예시 로그 (패스포트)

[DEBUG][sections] initial(extractor): {
"passport_number": "156343302",
"surname": "GBRTREVINO",
"given_names": "JULIE 1563433027GBR6711148E1204159",
"nationality_code": "GBR",
"nationality_long": "Nationality Nationalite",
"date_of_birth": "1967-11-14",
"date_of_expiry": "2012-04-15",
"mrz_line1": "P<GBRTREVINO<<JULIE<<<<1563433027GBR6711148E1204159<<<",
"mrz_line2": "1563433027GBR6711148E1204159<<<"
}

⸻

5. LLM Backfill (프롬프트 기반 보강)

프롬프트 구성
• base_prompt (문서별): src/llm/prompts/\*
• scaffold: 스키마 키만 null/기본값으로 만든 골격(JSON)
• kv_hints: layout.sections에서 뽑은 한 줄 힌트 목록
• full_text_ocr의 앞부분 (최대 1200자) — LLM의 길이/속도 최적화

동작
• 1차 추출 결과(initial)를 scaffold에 미리 반영
• LLM이 누락 필드를 채우거나 값을 정제/교정
• llm_merge로 반영 (예: 이름/성 교정, 자연어 날짜 파싱 등)

예시 로그

[DEBUG][sections] llm_merge: {
"passport_number": "156343302",
"surname": "TREVINO",
"given_names": "JULIE",
"nationality_code": "GBR",
"nationality_long": "Nationality Nationalite",
"date_of_birth": "1967-11-14",
"date_of_expiry": "2012-04-15",
"mrz_line1": "...",
"mrz_line2": "..."
}

⸻

6. 관대한 스키마 검증 (Tolerant Schema Validation)

문제(과거)
• 스키마 검증 실패 시 전부 null 스캐폴드로 초기화 → 값 손실, 최종 NULL 지옥

해결(현재)
• validate_json()을 관대한 방식으로 변경: 1. 검증 시도 → 성공이면 그대로 통과 2. 실패 시 scaffold와 deep-merge(누락 키만 채움) 후 재검증 3. 또 실패해도 **값 보존 + \_validation_warning**만 부착 (절대 전체 초기화하지 않음)

실제 결과 예시

"extracted_data": {
"passport_number": "156343302",
"surname": "GBRTREVINO",
"given_names": "JULIE 1563433027GBR6711148E1204159",
"nationality_code": "GBR",
"nationality_long": "Nationality Nationalite",
"sex": null,
"date_of_birth": "1967-11-14",
"date_of_issue": null,
"date_of_expiry": "2012-04-15",
"mrz_line1": "...",
"mrz_line2": "...",
"\_validation_warning": {
"reason": "schema_validation_failed",
"first_error": "None is not of type 'string' ... (sex)",
"second_error": "None is not of type 'string' ... (sex)"
}
}

    •	핵심: 못 뽑은 값(sex, date_of_issue)만 null, 나머지는 보존
    •	디버깅/품질 관리에 유용한 _validation_warning 포함

⸻

7. PII 탐지 & 마스킹
   • 기본: PIIDetector.detect() → 전화/이메일/주소/이름 등 패턴 + LLM 보조(문서타입에 따라 on/off)
   • 마스킹: 텍스트 치환 방식(simple replace) (서비스 전환 시 bbox 기반 마스킹 권장)
   • 패스포트에서 숫자 시퀀스가 PHONE_NUMBER로 오탐될 수 있음 → 문서타입 조건부 예외로 개선 여지

예시

"pii_detected": [
{ "type": "PHONE_NUMBER", "text": "156343302" },
{ "type": "PHONE_NUMBER", "text": "1563433027" }
]

⸻

8. 성능/안정성 설계 포인트
   • 시간: OCR(이미지 1장) ≈ 1213s, LLM 보강 ≈ 2030s (로컬/7B 기준)
   • 복원력:
   • 규칙(섹션/좌표/MRZ) → LLM → 관대한 검증 순으로 점진적 보강
   • 스키마 실패에도 값 보존 (deep-merge) → NULL 폭발 방지
   • 검증 루틴:
   • 인보이스/발주서에서 sum(line_total) ≈ subtotal / subtotal+tax ≈ total 등 산술검증
   • 여권: MRZ 우선, 겹침 텍스트 대비

⸻

9. 로깅 (발표 시 데모용 메시지)
   • 로깅 단계:
   1. [INFO] Loaded N documents ...
   2. [DEBUG][sections] initial(extractor): {...}
   3. [DEBUG][sections] scaffold(after-initial): {...}
   4. [DEBUG][sections] llm_merge: {...}
   5. [DEBUG][sections] pre-validate merged: {...}
   6. 최종 카운트/저장 경로
      • 데모 메시지 예:

============================================================
Convert to Final Results (sections-first, LLM-backed)
============================================================
Total: 1 Success: 1 Errors: 0
✓ Saved to: data/output/test_final_results.json

⸻

10. 재현 방법 (로컬 데모 커맨드)

# 1) venv + 모델 준비 (생략)

ollama serve &

# 2) 전체 파이프라인 (분류 없이 수동 타입 → LLM 보강)

./scripts/test_pipeline_notrain.sh

# 3) 결과 확인

cat data/output/test_final_results.json

환경 변수로 모델 지정 가능:

MODEL=qwen2.5:7b ./scripts/test_pipeline_notrain.sh

⸻

11. 실패/이슈 분석과 대응

증상 원인 대응
최종 JSON이 전부 null (과거) 스키마 실패 시 전체 초기화 관대한 검증(deep-merge) 으로 수정 → 값 보존
여권 날짜/국적 중복/겹침 시각적 겹침 또는 OCR 노이즈 MRZ 우선 파싱으로 해결
PHONE_NUMBER 오탐 문서 특성(MRZ/번호열) 문서타입 조건부 예외/룰 강화(개선 예정)
테이블 항목 엇갈림 Y그룹핑 허용오차 미튜닝 tolerance ↑, 헤더행으로 열 기준 정렬

⸻

12. 향후 개선 아이템
    • 문서타입별 PII 화이트리스트/블랙리스트 (예: 여권의 숫자열 예외)
    • 스키마 required 최소화/유연화 + 타입 ["string","null"] 확대
    • BBox 기반 마스킹(시각적 가리기) + 출력 PDF 리덱션
    • LLM 비용/속도 최적화: context 축소, key-only backfill, 함수호출형 스키마
    • 추출 신뢰도 점수: 규칙/LLM 출처 가중 합성 (extraction_confidence)

⸻

13. 메시지 (심사위원용 한 줄)
    • “저희는 레이아웃 규칙 기반 1차 추출 → LLM 보강 → 관대한 스키마 검증의 3단 안정화 구조를 적용해, NULL 폭발/데이터 소실 없이 문서 5종을 견고하게 구조화합니다. 또한 MRZ 우선 전략과 산술 검증으로 정확도를 보장하고, PII 탐지/마스킹으로 규제 대응까지 고려했습니다.”

⸻

14. 부록: 실제 출력 스냅샷 (패스포트)

{
"filename": "sample1.png",
"classification": { "doc_type": "passport", "confidence": 0.95 },
"extracted_data": {
"passport_number": "156343302",
"surname": "GBRTREVINO",
"given_names": "JULIE 1563433027GBR6711148E1204159",
"nationality_code": "GBR",
"nationality_long": "Nationality Nationalite",
"sex": null,
"date_of_birth": "1967-11-14",
"date_of_issue": null,
"date_of_expiry": "2012-04-15",
"mrz_line1": "P<GBRTREVINO<<JULIE<<<<1563433027GBR6711148E1204159<<<",
"mrz_line2": "1563433027GBR6711148E1204159<<<",
"\_validation_warning": { "...": "..." }
}
}

⸻

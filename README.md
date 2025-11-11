# Document Processing System

해커톤 제출물 - 문서 분류, OCR 및 구조화된 데이터 추출 시스템

## 시스템 요구사항

- Docker 20.10+
- Docker Compose 2.0+
- NVIDIA GPU (선택사항, GPU 가속 지원)
- 디스크 공간: 최소 15GB

## 빠른 시작

### 1. 입력 데이터 준비

`data/input/` 폴더에 처리할 문서를 넣으세요:

```bash
mkdir -p data/input data/output
cp your_documents/* data/input/
```

### 2. 실행 (GPU 버전)

```bash
docker-compose up --build
```

### 3. 실행 (CPU 버전)

```bash
docker-compose -f docker/docker-compose.cpu.yml up --build
```

### 4. 결과 확인

처리된 결과는 `data/output/final_results.json`에 저장됩니다.

## 프로젝트 구조

```
.
├── docker-compose.yml            # 메인 실행 설정 (GPU)
├── docker/
│   ├── Dockerfile                # 컨테이너 빌드 설정
│   └── docker-compose.cpu.yml    # CPU 버전 실행 설정
├── src/                          # 소스 코드
├── scripts/                      # 실행 스크립트
│   └── run_pipeline.sh          # 메인 파이프라인
├── config/                       # 설정 파일
├── models/                       # 학습된 분류 모델 (1.1GB)
├── data/
│   ├── input/                   # 입력 문서 폴더
│   └── output/                  # 출력 결과 폴더
├── requirements.txt             # Python 의존성
└── README.md                    # 이 파일
```

## 출력 형식

각 문서에 대해 다음 정보가 추출됩니다:

```json
{
  "filename": "invoice_123.pdf",
  "classification": {
    "doc_type": "invoice",
    "confidence": 0.98
  },
  "full_text_ocr": "전체 OCR 텍스트...",
  "extracted_data": {
    "vendor": "Company A",
    "invoice_date": "2025-08-19",
    "total_amount": 1500.75,
    "currency": "THB"
  },
  "summary": "문서 요약...",
  "pii_detected": [
    {
      "type": "PERSON_NAME",
      "text": "John Doe"
    }
  ]
}
```

## 기술 스택

- **OCR**: PaddleOCR (다국어 지원)
- **LLM**: Ollama (qwen2.5:7b)
- **분류 모델**: Custom trained model
- **문서 처리**: PyMuPDF, pdf2image
- **언어**: Python 3.11

## 주요 기능

### 핵심 기능
- ✅ 문서 분류 (5가지 유형)
- ✅ OCR 추출 (영문, 손글씨 포함)
- ✅ 구조화된 데이터 추출 (Invoice, Receipt)

### 보너스 기능
- ✅ 다국어 지원 (한국어, 일본어, 중국어, 태국어)
- ✅ 고급 요약 (보고서, 계약서)
- ✅ PII 탐지 및 마스킹

## 문제 해결

### GPU 관련 오류
```bash
# CPU 버전 사용
docker-compose -f docker-compose.cpu.yml up --build
```

### 권한 오류
```bash
chmod +x scripts/*.sh
```

### 포트 충돌
```bash
# Ollama 포트 변경 (docker-compose.yml)
ports:
  - "11435:11434"  # 다른 포트 사용
```

## 라이선스

MIT License

## 팀 정보

[팀 이름 및 멤버 정보]

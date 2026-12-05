# Synapse — SEAL Hackathon (Track 2: AI Response Engine)

Hệ thống **AI Response Engine** xử lý tương tác real-time, phân loại 3 nhánh (`reply` / `ignore` / `escalate`), tích hợp RAG cập nhật tri thức động, chống quá tải bằng Kafka Streaming & Retry/DLQ, kèm Dashboard Demo và bộ kiểm thử Pentest/Evaluation.

## Phân chia thư mục & Vai trò (Team 3 thành viên)

| Thành viên | Thư mục phụ trách | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **Tùng** | `services/streaming/`, `infra/` | Kafka/Redpanda streaming, Worker Pool chống sập AI, Retry/DLQ khi rớt mạng, đóng gói Docker |
| **Bình** | `services/ai_engine/` | Tiền xử lý NLP (teencode, emoji), phân loại 3 nhánh, RAG tri thức động, Multi-Agent & Guardrails |
| **Nhật** | `apps/dashboard/`, `services/sync_and_eval/` | Đồng bộ dữ liệu real-time, Simulator giả lập 10.000 input, Dashboard Demo & Escalation UI, Pentest & Eval |
| **Dùng chung** | `contracts/`, `data/` | Hợp đồng JSON đầu vào/đầu ra giữa các service, dữ liệu mẫu BTC & Knowledge Base |

## Cấu trúc dự án

```text
Synapse/
├── apps/
│   └── dashboard/          # (Nhật) Giao diện Demo & màn hình xử lý Escalate
├── contracts/              # JSON schema giao tiếp chuẩn giữa Streaming <-> AI <-> Dashboard
├── data/
│   ├── knowledge_base/     # Tài liệu RAG cập nhật real-time
│   └── samples/            # Dữ liệu mẫu & label từ BTC
├── infra/                  # Docker Compose (Kafka + Kafka UI + services)
├── services/
│   ├── ai_engine/          # (Bình) NLP, Classifier, RAG, Multi-Agent, Guardrails
│   ├── streaming/          # (Tùng) Kafka Producer/Consumer, Rate Limiter, Retry/DLQ
│   └── sync_and_eval/      # (Nhật) Knowledge Sync, Traffic Simulator, Pentest & Metrics
├── .env.example
├── .gitignore
└── README.md
```

## Khởi động hạ tầng Streaming (Kafka + Kafka UI)

```bash
cp .env.example .env
docker compose -f infra/docker-compose.yml up -d
```

Sau khi chạy xong, mở **Kafka UI** tại `http://localhost:8080` để theo dõi các topic và message real-time.

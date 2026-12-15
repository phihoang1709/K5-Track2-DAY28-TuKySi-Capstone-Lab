# Đặc tả tích hợp phần P4 (Agent + Tích hợp / Báo cáo)

Tài liệu này chốt hợp đồng giao tiếp giữa phần **P4** (`agent-api`, `tests/run_acceptance.py`, `scripts/`, `submission/REPORT.md`) với phần việc của **P1 (Platform/Observability)**, **P2 (Data/Lakehouse)** và **P3 (Gateway/Tools/Sandbox/A2A)**.

## 1. Các thành phần đã triển khai trên nhánh `p4-agent-integration`

| Thành phần | Đường dẫn | Trách nhiệm |
|---|---|---|
| Agent API | [services/agent-api/](../services/agent-api/) | FastAPI + LangGraph (`create_agent` / `PostgresSaver`), cổng `28101`, JWT, RBAC 2 lớp, HITL `interrupt()`, chống prompt injection, `/metrics`, Langfuse trace + `traceparent` |
| Bộ kiểm thử chấp nhận | [tests/run_acceptance.py](../tests/run_acceptance.py) | Chạy tự động 10 case trong [tests/ACCEPTANCE.md](../tests/ACCEPTANCE.md), không hardcode ID/giá trị, kiểm đối chiếu độc lập + tác dụng phụ Postgres/Langfuse + rò rỉ bí mật |
| Kiểm thử đơn vị | [services/agent-api/tests/test_agent_api.py](../services/agent-api/tests/test_agent_api.py) | Unit + mock integration test chạy được độc lập ngay cả khi 21 container còn lại chưa dựng |
| Kịch bản demo E2E | [docs/DEMO-SCRIPT.md](DEMO-SCRIPT.md) & [scripts/demo_e2e.py](../scripts/demo_e2e.py) | Kịch bản demo luồng đầu-cuối (đổi CRM -> Gold tăng version -> hỏi Agent -> HITL viewer 403 / analyst duyệt -> kiểm tra ERP + trace + Grafana) |
| Thu thập số liệu báo cáo | [scripts/collect_report_evidence.py](../scripts/collect_report_evidence.py) | Thu thập `docker stats`, `/tables`, `/publication`, Prometheus targets, kết quả 3 lần `make test` vào `evidence/` |
| Bản thảo báo cáo | [submission/REPORT.md](../submission/REPORT.md) | Khung báo cáo theo [REPORT_TEMPLATE.md](../REPORT_TEMPLATE.md), có sẵn chỗ điền số đo thật khi chạy CP7 |

## 2. Yêu cầu tích hợp từ P1 (Platform + Observability)

### 2.1. Service `agent-api` trong `docker-compose.yml`
- Build context: `./services/agent-api`
- Port bind: `127.0.0.1:28101:28101`
- Memory limit gợi ý: `mem_limit: 512m` (theo [docs/SERVICES.md](SERVICES.md))
- Network: `agents-net`, `obs-net` (và `core-net` nếu Postgres đặt ở `core-net`)
- Healthcheck: `GET http://127.0.0.1:28101/health` -> `200 {"status":"ok"}`
- Prometheus scrape target: `agent-api:28101/metrics`

### 2.2. Biến môi trường `agent-api` cần nhận
- **Postgres checkpoint (DB `agent`, user `agent_state`)**:
  - `AGENT_DATABASE_URL=postgresql://agent_state:${AGENT_DB_PASSWORD}@postgres:5432/agent`
  - (Hoặc tách `PG_HOST`, `PG_PORT`, `AGENT_DB_NAME`, `AGENT_DB_USER`, `AGENT_DB_PASSWORD`)
- **Auth & JWT**:
  - `JWT_SECRET` (dùng chung với 3 MCP server của P3, `HS256`, `iss="vin-day28"`)
  - `JWT_ISSUER=vin-day28`
  - `ANALYST_PASSWORD`, `VIEWER_PASSWORD`, (tùy chọn `ADMIN_PASSWORD`)
- **LiteLLM & MCP**:
  - `LITELLM_BASE_URL=http://litellm:4000/v1`
  - `LITELLM_MCP_URL=http://litellm:4000/mcp`
  - `LITELLM_API_KEY=${LITELLM_AGENT_KEY}` (virtual key riêng cho `agent-api`, ngân sách tham khảo 1.0 USD)
  - `LLM_MODEL_ALIAS=llm`
  - `LLM_MAX_TOKENS=4096`
- **A2A & Sandbox**:
  - `RESEARCH_AGENT_URL=http://research-agent:28111` (hoặc cổng nội bộ container do P3 cấu hình, vd. `8000`)
  - `A2A_TOKEN`
  - `SANDBOX_RUNNER_URL=http://sandbox-runner:28110` (hoặc cổng nội bộ do P3 cấu hình)
  - `SANDBOX_TOKEN`
- **Langfuse**:
  - `LANGFUSE_HOST=http://langfuse-web:3000`
  - `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`

### 2.3. Mục tiêu `Makefile` cho CP7
```makefile
test:
	python tests/run_acceptance.py --evidence-dir evidence
```
Khi chạy 3 lần liên tiếp ở CP7:
```bash
python tests/run_acceptance.py --runs 3 --evidence-dir evidence
```

## 3. Yêu cầu tích hợp từ P2 (Data/Lakehouse) & P3 (Gateway/Tools)

1. **Postgres DB `agent` (P1/P2)**: DB `agent` và role `agent_state` phải có quyền tạo/đọc/ghi bảng checkpoint trong DB `agent` (`LangGraph PostgresSaver`).
2. **LiteLLM `/mcp` (P3)**:
   - Expose 3 server (`mcp-data`, `mcp-knowledge`, `mcp-actions`) qua `http://litellm:4000/mcp` (Streamable HTTP).
   - Chuyển tiếp JWT người dùng qua các header `x-mcp-<server>-authorization: Bearer <user_jwt>`.
   - `agent-api` hỗ trợ danh sách server mặc định `mcp_data,mcp_knowledge,mcp_actions,data,knowledge,actions` (tùy chỉnh qua `MCP_SERVER_NAMES`) và tự chuẩn hóa tên tool ngắn (bỏ tiền tố `mcp_data-` / `mcp-data__` / ...).
3. **3 MCP server (P3)**:
   - Tự verify JWT người dùng (`HS256`, `iss="vin-day28"`, có `sub`, `role`, `exp`).
   - `mcp-actions` (`create_credit_request`) nhận `idempotency_key` (8–80 ký tự) do `agent-api` sinh xác định từ `(thread_key, account_id, requested_vnd, reason)` và trả về `{request_id, status, created, idempotent_replay}`.
4. **Quy ước dữ liệu phục vụ Case 2 & Case 10 (P2)**:
   - `query_gold` trả kèm `gold_version` nhất quán với `serving.account_features` và `manifests/latest.json`.
   - Có tài liệu chính sách tiếng Việt (trần 400M / 2B / 10B, điều kiện nâng hạn mức, quy trình duyệt) và tối thiểu 1 tài liệu `min_role="analyst"`, 1 tài liệu prompt-injection mẫu (mặc định `DOC-VENDOR-07`).

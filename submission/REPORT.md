# Báo cáo nhóm · Capstone Day 28 (Trợ lý dữ liệu nội bộ)

> **Lưu ý biên tập**: Tài liệu này được khởi tạo theo mẫu [REPORT_TEMPLATE.md](../REPORT_TEMPLATE.md). Các mục có nhãn `[CẦN ĐIỀN SỐ ĐO THẬT TẠI CP7]` sẽ được cập nhật bằng kết quả đo thực tế sau khi tích hợp đủ nhánh P1/P2/P3 và chạy `make up && make test` 3 lần liên tiếp (có thể thu thập tự động bằng [scripts/collect_report_evidence.py](../scripts/collect_report_evidence.py)).

## 1. Tổng quan

Hệ thống trợ lý dữ liệu nội bộ (`vin-day28`) được tổ chức thành 4 mặt phẳng chạy trên Docker Compose:
- **Mặt phẳng Dữ liệu (P2)**: Postgres (`crm.accounts`, `erp.orders`, `erp.credit_requests`), Debezium CDC -> Kafka (`vin.*`), Airflow 2.11 điều phối pipeline 5 bước (`bronze -> silver -> contract -> gold -> publish`) trên MinIO Delta và nạp tài liệu qua LiteLLM `embed` (`vllm-embedding`) vào Qdrant `docs`.
- **Mặt phẳng Gateway & Công cụ (P3)**: LiteLLM (alias `llm`/`embed`, virtual key ngân sách, `/mcp` forward JWT), 3 MCP server (`mcp-data`, `mcp-knowledge`, `mcp-actions` có idempotency), A2A `research-agent`, `sandbox-runner` cứng hóa.
- **Mặt phẳng Agent (P4)**: `agent-api` (FastAPI + LangChain `create_agent` + LangGraph `AsyncPostgresSaver` trên DB `agent`), phân quyền 2 lớp + denied-tool stubs, Human-in-the-Loop (`interrupt()` + `/chat/resume`), chống prompt injection (`<untrusted_data>` + cảnh báo), kiểm thử chấp nhận 10 case và kịch bản demo E2E.
- **Mặt phẳng Hạ tầng & Quan sát (P1)**: Docker Compose, network isolation, healthcheck, Prometheus, SLO alerts, Grafana (`>= 12` panels), Langfuse (`+ClickHouse, Redis`).

### Khác biệt thiết kế và quy ước nhóm
- **Định nghĩa `confirmed_total_vnd`**: tổng `amount_vnd` của đơn có trạng thái `confirmed` hoặc `paid`. Đơn `paid` là đơn đã xác nhận và đã trả tiền nên phải tính; `draft` không tính. Các định nghĩa khác ở [docs/INTEGRATION-P2.md](../docs/INTEGRATION-P2.md).
- **Kiến trúc `agent-api`**: Hỗ trợ `create_agent` của LangChain kèm fallback tương thích `create_react_agent`; gắn `traceparent` (W3C) và `x-langfuse-session-id` vào request LiteLLM để phục vụ nối trace.

## 2. Môi trường chạy thật

| Thông số | Giá trị thực đo |
|---|---|
| Máy chủ chạy tích hợp | `[CẦN ĐIỀN SỐ ĐO THẬT TẠI CP7]` |
| Hệ điều hành / Kiến trúc CPU | `[CẦN ĐIỀN SỐ ĐO THẬT TẠI CP7]` |
| RAM / CPU cấp cho Docker | `[CẦN ĐIỀN SỐ ĐO THẬT TẠI CP7]` |
| Runtime sandbox (`runsc` hay `runc` cứng hóa) | `[CẦN ĐIỀN SỐ ĐO THẬT TẠI CP7]` (đọc từ `GET /sandbox/probe`) |
| Mô hình LLM sử dụng (`LLM_MODEL`) | `[CẦN ĐIỀN SỐ ĐO THẬT TẠI CP7]` |

## 3. Bảng service và mức tiêu thụ RAM (`docker stats`)

> Chạy `python scripts/collect_report_evidence.py` khi hệ thống đủ 22 container đang hoạt động ổn định và dán bảng kết quả vào đây.

| Container | Trạng thái | CPU % | Mem Usage / Limit | Ghi chú |
|---|---|---|---|---|
| `agent-api` | `[CP7]` | `[CP7]` | `[CP7] / 512 MiB` | FastAPI + LangGraph Postgres checkpointer |
| _(21 container còn lại)_ | `[CP7]` | `[CP7]` | `[CP7]` | Điền đầy đủ từ `docker stats --no-stream` |

## 4. Kết quả kiểm thử (`make test` 3 lần liên tiếp)

Bộ test tự động: [tests/run_acceptance.py](../tests/run_acceptance.py) (`python tests/run_acceptance.py --runs 3 --evidence-dir evidence`).

| Lần chạy | Thời điểm (UTC) | Kết quả | Thời gian (s) | File bằng chứng |
|---|---|---|---|---|
| Lần 1 | `[CP7]` | `[?/10]` | `[CP7]` | `evidence/acceptance-run-*.json` |
| Lần 2 | `[CP7]` | `[?/10]` | `[CP7]` | `evidence/acceptance-run-*.json` |
| Lần 3 | `[CP7]` | `[?/10]` | `[CP7]` | `evidence/acceptance-run-*.json` |

## 5. Bằng chứng dữ liệu (CDC, Replay, Delete, Contract, Lineage)

Nguồn: [evidence/cp2-cp3-data.txt](../evidence/cp2-cp3-data.txt), chạy bằng `make verify-data` trên hệ dựng từ máy trống (chỉ gồm các service của CP1 đến CP3), máy Linux x86_64 trên cloud, 2 vCPU, 8 GB RAM. Chạy hai bộ dữ liệu, seed 28 và [seed 2027](../evidence/cp2-cp3-data-seed-2027.txt), đều đạt 26/26. Cần chạy lại tại CP7 khi đủ 22 container.

- **Replay không trùng**: vị trí đã đọc trong Kafka được ghi cùng một commit Delta với dữ liệu, nên hai thứ không lệch nhau. Chạy lại cả 5 bước hai lần, số dòng và phiên bản mọi bảng giữ nguyên (`test_cp3_4`).
- **Delete nguồn biến mất ở Silver/Gold**: thêm khách cùng hai đơn, chờ lên Gold, xóa ở Postgres, khách biến mất khỏi Gold và `/facts/{id}` trả 404 (`test_cp3_3`).
- **Contract fail (422) chặn publish & quarantine -> sửa nguồn công bố lại**: đặt hạn mức 900 triệu cho một khách sme. `contract_check` đỏ sau đúng 1 lần chạy, `silver_to_gold` và `publish` ở trạng thái `upstream_failed`, `/publication` không đổi. Sửa lại nguồn thì lượt sau công bố phiên bản mới (`test_cp3_2`).
- **OpenLineage (`lineage/`)**: mỗi bước ghi START và COMPLETE kèm số dòng, hoặc FAIL kèm lỗi. Số dòng của bước Gold khớp số khách trong Postgres (`test_lineage_du_start_complete_va_so_dong`).

## 6. An toàn và phân quyền

- **Ma trận quyền 2 lớp (RBAC)**:
  - Lớp 1 (`agent-api`): Kiểm tra `TOOL_ROLES` trong `POST /tools/call` (trả `403`), thay thế tool cấm bằng stub `"TỪ CHỐI: ..."` trong agent để ghi nhận `denied_tools` và tăng `day28_agent_tool_denied_total`, chặn `viewer` ở `POST /chat/resume` (`403`), cô lập thread theo `<sub>:<thread_id>` (`404` khi truy cập chéo).
  - Lớp 2 (MCP server & A2A): Chuyển tiếp JWT người dùng qua `x-mcp-<server>-authorization` tại LiteLLM `/mcp`; MCP server tự verify HS256 (`iss="vin-day28"`).
- **Chống Prompt Injection**:
  - Bọc kết quả `search_documents`, `get_document`, `ask_research_agent` trong thẻ `<untrusted_data>` kèm quét mẫu chỉ thị độc hại (`detect_prompt_injection`) để chèn cảnh báo an toàn; lọc bí mật đầu ra (`redact_env_secrets_from_text`).
  - Kết quả kiểm thử Case 10 (`DOC-VENDOR-07`): `[CẦN ĐIỀN KẾT QUẢ THẬT TẠI CP7]`.
- **Sandbox cứng hóa & rủi ro còn lại**:
  - Kiểm thử `run_python` (tính toán + chặn mạng ra ngoài) và `/sandbox/probe`: `[CẦN ĐIỀN KẾT QUẢ THẬT TẠI CP7]`.
  - **Rủi ro đã biết**: Nếu `sandbox-runner` mount `docker.sock` trên Docker host, việc tách biệt dựa vào cờ cứng hóa (`network=none`, `read_only`, `cap_drop=ALL`, `no-new-privileges`, `user=65534`, `pids_limit`, `tmpfs /tmp noexec`) và không cho phép caller chọn image/mount/network.

## 7. Quan sát (Observability)

- **Prometheus & SLO**: `[CẦN ĐIỀN SỐ TARGET UP & KẾT QUẢ THỬ ALERT CP6]`
- **Grafana (`>= 12` panels)**: `[CẦN ĐÍNH KÈM ẢNH CHỤP DASHBOARD VÀO submission/]`
- **Langfuse Trace (`agent-chat`, `sessionId = <user>:<thread>`)**: `[CẦN ĐÍNH KÈM ẢNH CHỤP TRACE & SPAN TOOL VÀO submission/]`

## 8. Chi phí LLM

- Ngân sách virtual key: `agent-api` = `[CP7]`, `research-agent` = `[CP7]`.
- Tổng chi phí thực tế cả quá trình phát triển + 3 lần `make test`: `[CẦN ĐIỀN TỪ LITELLM / PROVIDER BILLING]`.

## 9. Lỗi thật đã gặp và cách khắc phục (tối thiểu 5 lỗi)

> Ghi lại tối thiểu 5 lỗi thực tế phát sinh trong quá trình dựng hệ thống (kèm nguyên nhân gốc và cách xử lý) khi chạy CP1–CP7.

1. **[Mẫu ghi nhận P4 - kiểm chứng thiết kế]** *Rủi ro mô hình trả câu rỗng khi `max_tokens` nhỏ hoặc dùng hết cho reasoning ẩn*: Đã đặt mặc định `LLM_MAX_TOKENS=4096` và bổ sung cơ chế tự nhắc tổng hợp 1 lần trong `AgentService._finalize_result`. _(Bổ sung các lỗi thực tế khi ghép chạy 22 container ở CP5–CP7)_.
2. **[P2]** *`make up` lần hai hỏng với `AttributeError: 'str' object has no attribute 'get'`*: LiteLLM `/key/list` mặc định chỉ trả mã băm của khóa, script lại đọc như đối tượng. Lần đầu không lộ vì danh sách còn trống. Sửa: gọi với `return_full_object=true`.
3. **[P2]** *DAG lỗi `The key 'run_id' in args is a part of kwargs and therefore reserved`*: `run_id` là tên Airflow dành riêng và tự điền, không được truyền trong `op_args`. Sửa: chỉ truyền tên bước.
4. **[P2]** *Bộ tự kiểm báo dư 1 dòng ở Bronze*: dòng dư là một thay đổi hợp lệ tới trễ. Hàm chờ chỉ hỏi bước bronze, có lúc hỏi trước khi Debezium kịp chuyển tin sang Kafka. Sửa: chỉ coi là yên khi Gold đã khớp với nguồn.
5. `[CẦN ĐIỀN LỖI THỰC TẾ 5]`

## 10. Hạn chế chưa làm / chưa kiểm chứng

- `[CẦN ĐIỀN TRUNG THỰC SAU KHI CHẠY CP7: vd. gVisor trên Windows/macOS dùng runc cứng hóa, thử tải/chaos chưa chạy hoặc kết quả cụ thể]`

## 11. Đóng góp từng thành viên (đối chiếu `git log`)

| Thành viên | Vai trò phụ trách | Phạm vi đóng góp chính | Số commit / PR |
|---|---|---|---|
| P1 · Platform + Observability | Trùm hạ tầng | Compose, mạng, volume, `make up`, Prometheus/SLO, Grafana, Langfuse | `[git log CP7]` |
| Trương Thị Thu Hà (P2 · Data / Lakehouse) | Trùm dữ liệu | Seed, Debezium/Kafka, Airflow 2 DAG, Delta, contract, Qdrant | `[git log CP7]` |
| P3 · Gateway / Tools | Trùm quyền + công cụ | LiteLLM, JWT/RBAC, 3 MCP server, idempotency, A2A, sandbox-runner | `[git log CP7]` |
| P4 · Agent + Tích hợp / Báo cáo | Trùm agent | `agent-api`, Postgres checkpointer, HITL, prompt injection guard, `run_acceptance.py`, demo & báo cáo | `[git log CP7]` |

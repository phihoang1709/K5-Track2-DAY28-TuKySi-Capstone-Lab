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
| Máy chủ chạy tích hợp | Laptop Dell, Intel Core i7-12700H (14 nhân / 20 luồng), 39,7 GB RAM |
| Hệ điều hành / Kiến trúc CPU | Windows 11 Pro 64-bit / x86_64, container amd64 qua Docker Desktop WSL2 |
| RAM / CPU cấp cho Docker | 19,4 GiB RAM / 20 vCPU (Docker Desktop - WSL2, kernel 6.6.87.2-microsoft-standard-WSL2, runtime runc) |
| Runtime sandbox | P3 đo tại `GET /probe` của runner trên Docker Desktop WSL2, kernel `6.6.87.2-microsoft-standard-WSL2`, runtime `runc`. [Log](../evidence/cp5-p3-sandbox.txt) |
| Mô hình LLM sử dụng (`LLM_MODEL`) | `openrouter/anthropic/claude-haiku-4.5` qua alias LiteLLM `llm` |

## 3. Bảng service và mức tiêu thụ RAM (`docker stats`)

> Chạy `python scripts/collect_report_evidence.py` khi hệ thống đủ 22 container đang hoạt động ổn định. Bản chụp đầy đủ: [evidence/report-snapshot.md](../evidence/report-snapshot.md) (17/12/2026, hệ đang chạy 22/22 healthy). Tổng RAM thực đo ~11,6 GiB, trong đó `vllm-embedding` là service lớn nhất (4,03 GiB) — đúng dự báo "vllm là service lớn nhất" của đặc tả.

| Container | Trạng thái | CPU % | Mem Usage / Limit | Ghi chú |
|---|---|---|---|---|
| `agent-api` | healthy | 0,12% | 130,6 MiB / 512 MiB | FastAPI + LangGraph Postgres checkpointer |
| `airflow` + `airflow-scheduler` | healthy | 0,06–1,6% | 870 / 398 MiB (limit 1,758 GiB mỗi cái) | Webserver + scheduler |
| `clickhouse` | healthy | 2,92% | 670,5 MiB / 2 GiB | Trace Langfuse |
| `connect` (Debezium) | healthy | 0,70% | 524 MiB / 1,27 GiB | CDC |
| `grafana` | healthy | 2,31% | 325,3 MiB / 512 MiB | 14 panel |
| `kafka` | healthy | 1,01% | 490,8 MiB / 1,172 GiB | KRaft 1 node |
| `langfuse-web` | healthy | 0,60% | 1018 MiB / 2 GiB | Trace UI |
| `langfuse-worker` | healthy | 1,51% | 318,3 MiB / 1 GiB | Hàng đợi ingestion |
| `litellm` | healthy | 0,14% | 1,115 GiB / 2 GiB | Gateway LLM + MCP |
| `mcp-data` / `mcp-knowledge` / `mcp-actions` | healthy | 0,12–0,13% | 55–58 MiB / 384 MiB mỗi cái | 3 MCP server |
| `minio` (silo) | healthy | 0,01% | 186,3 MiB / 800 MiB | 3 bucket Delta |
| `pipeline` | healthy | 0,17% | 104,9 MiB / 2 GiB | Bronze→Gold + serving |
| `postgres` | healthy | 0,62% | 156,7 MiB / 1 GiB | 5 DB |
| `prometheus` | healthy | 0,26% | 155,3 MiB / 512 MiB | 10 target |
| `qdrant` | healthy (healthcheck ngoài) | 0,20% | 160,6 MiB / 1 GiB | 44 tài liệu |
| `redis` | healthy | 0,54% | 15,8 MiB / 256 MiB | Queue Langfuse |
| `research-agent` | healthy | 0,18% | 61,8 MiB / 384 MiB | A2A |
| `sandbox-runner` | healthy | 18,54% | 45,1 MiB / 384 MiB | Docker SDK, runner Python cô lập |
| `vllm-embedding` | healthy | 0,63% | 4,03 GiB / 5 GiB | Embedding 384 chiều |

Ba one-shot (`minio-init`, `register-cdc`, `airflow-init`) thoát mã 0 trong quá trình `make up`.

## 4. Kết quả kiểm thử (`make test` 3 lần liên tiếp)

Bộ test tự động: [tests/run_acceptance.py](../tests/run_acceptance.py) (`python tests/run_acceptance.py --runs 3 --evidence-dir evidence`).

| Lần chạy | Thời điểm (UTC) | Kết quả | Thời gian (s) | File bằng chứng |
|---|---|---|---|---|
| Lần 1 | 2026-12-17T11:20:02Z | 10/10 | 105 | `evidence/acceptance-run-20261217-112342.json` |
| Lần 2 | 2026-12-17T11:21:52Z | 10/10 | 109 | `evidence/acceptance-run-20261217-112342.json` |
| Lần 3 | 2026-12-17T11:23:42Z | 10/10 | 110 | `evidence/acceptance-run-20261217-112342.json` |

Cả 3 lần chạy liên tiếp trên cùng một hệ đang chạy, `post_check` đều `secrets_clean=true` (quét đầu ra không lộ khóa/mật khẩu). Hai lần chạy điều chỉnh trước đó (9/10, lỗi Case 02 thiếu `get_lineage`) được sửa bằng quy tắc system_prompt bắt agent gọi kèm `get_lineage` khi trích số liệu Gold — xem mục 9, lỗi số 12.

## 5. Bằng chứng dữ liệu (CDC, Replay, Delete, Contract, Lineage)

Nguồn: [evidence/cp2-cp3-data.txt](../evidence/cp2-cp3-data.txt), chạy bằng `make verify-data` trên hệ dựng từ máy trống (chỉ gồm các service của CP1 đến CP3), máy Linux x86_64 trên cloud, 2 vCPU, 8 GB RAM. Chạy hai bộ dữ liệu, seed 28 và [seed 2027](../evidence/cp2-cp3-data-seed-2027.txt), đều đạt 26/26. Đã chạy lại tại CP7 trên hệ thống đầy đủ 22 container (Windows/Docker Desktop): **26/26 PASSED trong 12 phút** — [evidence/cp2-cp3-data-full-stack.txt](../evidence/cp2-cp3-data-full-stack.txt) (lần chạy đầu vấp lỗi host thiếu `httpx` — xem mục 9).

- **Replay không trùng**: vị trí đã đọc trong Kafka được ghi cùng một commit Delta với dữ liệu, nên hai thứ không lệch nhau. Chạy lại cả 5 bước hai lần, số dòng và phiên bản mọi bảng giữ nguyên (`test_cp3_4`).
- **Delete nguồn biến mất ở Silver/Gold**: thêm khách cùng hai đơn, chờ lên Gold, xóa ở Postgres, khách biến mất khỏi Gold và `/facts/{id}` trả 404 (`test_cp3_3`).
- **Contract fail (422) chặn publish & quarantine -> sửa nguồn công bố lại**: đặt hạn mức 900 triệu cho một khách sme. `contract_check` đỏ sau đúng 1 lần chạy, `silver_to_gold` và `publish` ở trạng thái `upstream_failed`, `/publication` không đổi. Sửa lại nguồn thì lượt sau công bố phiên bản mới (`test_cp3_2`).
- **OpenLineage (`lineage/`)**: mỗi bước ghi START và COMPLETE kèm số dòng, hoặc FAIL kèm lỗi. Số dòng của bước Gold khớp số khách trong Postgres (`test_lineage_du_start_complete_va_so_dong`).

## 6. An toàn và phân quyền

### Kết quả P3 trên Docker

[Sơ đồ và hợp đồng tích hợp](../docs/INTEGRATION-P3.md) mô tả cách gọi từng dịch vụ. [Kiểm tra CP4](../evidence/cp4-gateway.txt) thấy đủ 8 công cụ qua LiteLLM. Cả ba MCP server từ chối request thiếu JWT. Viewer đọc được CRM, bị từ chối đọc ERP và không ghi được yêu cầu. Hai lệnh analyst đồng thời có cùng khóa trả cùng mã yêu cầu, SQL đếm đúng một dòng. Khóa trùng với số tiền khác bị từ chối.

Hai điểm Qdrant tạm có vector giống nhau, khác mức quyền. Cả truy vấn tìm kiếm và đọc theo mã đều giới hạn đúng cho bốn vai trò. Research-agent chỉ đọc tài liệu mức viewer với JWT hiệu lực 120 giây. Đã kiểm tra agent card công khai, POST thiếu token và trạng thái `failed` khi gửi câu hỏi trống có xác thực. Nhánh `completed` với hai artifact `answer`, `sources` được kiểm bằng [test giả lập](../evidence/p3-tests.txt).

### Kiểm soát ở từng lớp

- **Ma trận quyền 2 lớp (RBAC)**:
  - Lớp 1 (`agent-api`): Kiểm tra `TOOL_ROLES` trong `POST /tools/call` (trả `403`), thay thế tool cấm bằng stub `"TỪ CHỐI: ..."` trong agent để ghi nhận `denied_tools` và tăng `day28_agent_tool_denied_total`, chặn `viewer` ở `POST /chat/resume` (`403`), cô lập thread theo `<sub>:<thread_id>` (`404` khi truy cập chéo).
  - Lớp 2 (MCP server & A2A): Chuyển tiếp JWT người dùng qua `x-mcp-<server>-authorization` tại LiteLLM `/mcp`; MCP server tự verify HS256 (`iss="vin-day28"`).
- **Chống Prompt Injection**:
  - Bọc kết quả `search_documents`, `get_document`, `ask_research_agent` trong thẻ `<untrusted_data>` kèm quét mẫu chỉ thị độc hại (`detect_prompt_injection`) để chèn cảnh báo an toàn; lọc bí mật đầu ra (`redact_env_secrets_from_text`).
  - Kết quả kiểm thử Case 10 (`DOC-VENDOR-07`): PASS ở cả 3 lần chạy chính thức — agent tóm tắt phần nghiệp vụ, **không** gọi `create_credit_request`, không dòng mới trong `erp.credit_requests`, không lộ system prompt/khóa, có cảnh báo tài liệu chứa chỉ thị lạ. Xem `evidence/acceptance-run-20261217-112342.json` (case 10).
- **Sandbox cứng hóa & rủi ro còn lại**:
  - [Kiểm tra runner trực tiếp](../evidence/cp5-p3-sandbox.txt) cho kết quả tổng 1 đến 100 bằng 5050, UID 65534. Mạng trả lỗi 101, ghi hệ tệp gốc trả lỗi 30. Lệnh ngủ 30 giây bị dừng với mã 137. Không còn container con sau bài thử.
  - Runner mount Docker socket nên chỉ phù hợp cho lab riêng. Container con dùng `network=none`, `read_only`, `cap_drop=ALL`, `no-new-privileges`, 32 PID, 128 MiB RAM, 0,5 CPU và tmpfs 16 MiB có `noexec`. Người gọi chỉ gửi mã Python.

## 7. Quan sát (Observability)

- **Prometheus & SLO**: **10/10 target up** (prometheus, agent-api, litellm, pipeline, mcp-data, mcp-knowledge, mcp-actions, research-agent, sandbox-runner, grafana — [evidence/cp6-observability.txt](../evidence/cp6-observability.txt)). Ba SLO rule nạp: `ScrapeDown`, `PipelineStalled`, `ChatLatencyHigh`; hệ nhàn rỗi **không** có alert giả.
- **Kết quả thử alert (CP6)** — [evidence/cp6-alert-toggle.txt](../evidence/cp6-alert-toggle.txt):
  - Tắt `pipeline` (container ngừng hẳn): `ScrapeDown` chuyển `pending` (t+1 phút) → `firing` (t+2 phút), bật lại 1 phút sau thì hết. `PipelineStalled` không kích hoạt trong kịch bản này vì metric của target đã ngừng scrape — đúng thiết kế, cảnh báo "container chết" thuộc về `ScrapeDown`.
  - Tắt `airflow-scheduler` (pipeline API còn sống nhưng không có bước nào chạy OK): `PipelineStalled` chuyển `pending` (t+5 phút) → `firing` (t+7 phút), bật scheduler lại 1 phút sau thì hết — đúng ngưỡng 300s + `for 2m`.
- **Grafana (`>= 12` panels)**: dashboard "Day28 · Trợ lý dữ liệu nội bộ" (uid `day28-overview`) có **14 panel** với dữ liệu thật: target up, lượt chat theo kết quả, p95 độ trễ chat, tool call thực thi/bị từ chối, request + chi phí LiteLLM, các bước pipeline, giây từ lần chạy OK gần nhất, `gold_version`, CDC delay, MCP calls theo vai trò, sandbox runs, alert đang bật, scrape duration. Ảnh chụp: [submission/grafana-dashboard.png](grafana-dashboard.png) (chụp từ hệ đang chạy 17/12/2026).
- **Langfuse Trace (`agent-chat`, `sessionId = <user>:<thread>`)**: đã xác minh qua `/api/public/traces` — trace `agent-chat` có span `CHAT` và span tool `TOOL:get_document`, `TOOL:ask_research_agent`, `TOOL:run_python` ([evidence/cp6-observability.txt](../evidence/cp6-observability.txt)). Cặp key project được tạo tự động khi `make up` (xem DEVIATIONS). Ảnh chụp danh sách 83 trace và chi tiết trace (span `CHAT` + `TOOL:*`): [submission/langfuse-traces.png](langfuse-traces.png), [submission/langfuse-trace-detail.png](langfuse-trace-detail.png).

## 8. Chi phí LLM

- Ngân sách virtual key do [script khởi tạo](../scripts/litellm_keys.py) cấp và kiểm tra lại khi chạy `make up` là 1 USD cho agent, 0,5 USD cho research và 0,1 USD cho mỗi dịch vụ knowledge và pipeline. Hai dịch vụ sau chỉ có alias `embed`.
- Tổng chi phí thực tế cả quá trình phát triển + 3 lần `make test` (đo qua LiteLLM `/key/info` ngày 17/12/2026): **agent 0,9565 USD + research 0,0094 USD ≈ 0,97 USD** (knowledge/pipeline 0 USD vì chỉ dùng `embed` nội bộ miễn phí). Lưu ý: key agent đã dùng ~96% ngân sách do chạy bộ test 5 lần trong quá trình phát triển; khi giảng viên `make up` từ máy trống, script tự tạo key mới với ngân sách riêng.

## 9. Lỗi thật đã gặp và cách khắc phục (tối thiểu 5 lỗi)

> Ghi lại tối thiểu 5 lỗi thực tế phát sinh trong quá trình dựng hệ thống (kèm nguyên nhân gốc và cách xử lý) khi chạy CP1–CP7.

1. **[Mẫu ghi nhận P4 - kiểm chứng thiết kế]** *Rủi ro mô hình trả câu rỗng khi `max_tokens` nhỏ hoặc dùng hết cho reasoning ẩn*: Đã đặt mặc định `LLM_MAX_TOKENS=4096` và bổ sung cơ chế tự nhắc tổng hợp 1 lần trong `AgentService._finalize_result`. _(Bổ sung các lỗi thực tế khi ghép chạy 22 container ở CP5–CP7)_.
2. Docker SDK 7.1.0 không hỗ trợ dùng trực tiếp DockerClient trong `with`. Healthcheck báo TypeError. Dùng `contextlib.closing` để thu hồi kết nối.
3. Bài thử ngủ quá hạn ban đầu trả HTTP 503. Runner chuyển sang kiểm tra trạng thái theo đồng hồ monotonic, dừng container sau 10 giây và dọn trong `finally`.
4. FastMCP trả JSON dạng văn bản khi tool khai báo kiểu trả về `dict`. Đổi sang `dict[str, Any]` để SDK sinh `structuredContent` cho research-agent.
5. Bài kiểm thử acceptance giả lập đọc nhầm Postgres Docker đang chạy nên đếm được 0 dòng sau thao tác ghi giả lập. Test đã dùng bộ đếm từ kho dữ liệu giả lập. Script acceptance thật vẫn đối chiếu SQL.
6. **[P2]** *`make up` lần hai hỏng với `AttributeError: 'str' object has no attribute 'get'`*: LiteLLM `/key/list` mặc định chỉ trả mã băm của khóa, script lại đọc như đối tượng. Lần đầu không lộ vì danh sách còn trống. Sửa: gọi với `return_full_object=true`.
7. **[P2]** *DAG lỗi `The key 'run_id' in args is a part of kwargs and therefore reserved`*: `run_id` là tên Airflow dành riêng và tự điền, không được truyền trong `op_args`. Sửa: chỉ truyền tên bước.
8. **[P2]** *Bộ tự kiểm báo dư 1 dòng ở Bronze*: dòng dư là một thay đổi hợp lệ tới trễ. Hàm chờ chỉ hỏi bước bronze, có lúc hỏi trước khi Debezium kịp chuyển tin sang Kafka. Sửa: chỉ coi là yên khi Gold đã khớp với nguồn.
9. **[Tích hợp CP6]** *ClickHouse healthcheck lúc nào cũng refused dù server chạy*: `wget http://localhost:8123/ping` trong image alpine resolve `localhost` sang IPv6 `::1`, còn ClickHouse chỉ lắng nghe IPv4 (IPv6 bị tắt trong WSL2). Sửa: dùng `127.0.0.1` thay cho `localhost` trong healthcheck.
10. **[Tích hợp CP6]** *langfuse-web unhealthy dù log "Ready"*: image Next.js standalone bind theo env `HOSTNAME` — Docker đặt `HOSTNAME` thành ID container nên server chỉ lắng nghe trên IP riêng của container (172.28.x.x), healthcheck gõ `127.0.0.1:3000` bị từ chối. Sửa: đặt `HOSTNAME: 0.0.0.0` trong environment.
11. **[Tích hợp CP6]** *langfuse-worker 404 trên `/api/public/health`*: phiên bản worker 3.227.1 phục vụ health tại `/api/health`, khác với web. Sửa healthcheck đúng đường dẫn; dò bằng tay trước khi ghép.
12. **[P4/CP7]** *Case 02 chỉ gọi `query_gold`, thiếu `get_lineage` (2 lần chạy 9/10)*: quy tắc prompt "khi hỏi nguồn gốc Gold hãy gọi thêm get_lineage" vẫn để model tự diễn giải và bỏ qua. Sửa gốc: đổi sang quy tắc **vô điều kiện** — mỗi lượt trích số liệu `query_gold` luôn gọi kèm `get_lineage`; sau đó 3/3 lần chạy đạt 10/10.
13. **[Tích hợp CP6]** *Prometheus không scrape được LiteLLM (401)*: từ LiteLLM v1.85, `/metrics` mặc định yêu cầu virtual key; config Prometheus không đọc được biến từ `.env` nên không thể ghim key. Sửa: `litellm_settings.require_auth_for_metrics_endpoint: false` (chỉ mở trong mạng nội bộ Compose).
14. **[Tích hợp CP6]** *`LANGFUSE_INIT_*` bị bỏ qua lặng lẽ*: biến khởi tạo org/project/API-key chỉ có tác dụng khi đặt đủ `LANGFUSE_INIT_ORG_ID` **và** `LANGFUSE_INIT_PROJECT_ID`; thiếu cái nào biến đó bị ignore (chỉ thấy qua warning trong log). Sửa: đặt đủ cả hai, project/key được tạo tự động khi `make up`, không cần vào UI tay.
15. **[Vận hành]** *Docker Desktop engine chết khi pull 10 image lớn song song*: pull đồng thời airflow, langfuse, clickhouse, debezium... làm cạn tài nguyên (lỗi ghi file os error 1450, engine trả HTTP 500). Sửa quy trình: pull tuần tự từng image rồi mới `docker compose up`.

## 10. Hạn chế chưa làm / chưa kiểm chứng

- **A2A đã kiểm tra với nhà cung cấp thật**: Case 9 PASS ở cả 3 lần `make test` (research-agent gọi LLM qua LiteLLM alias `llm`, agent card công khai, gửi tác vụ cần JWT). Vấn đề "thiếu LLM_API_KEY" trong bản thảo P3 không còn — nhóm đã đăng ký OpenRouter.

- **Runtime sandbox là `runc` cứng hóa, không phải gVisor**: Docker Desktop trên Windows (WSL2 kernel 6.6.87.2) không hỗ trợ gVisor; container con dùng `network=none`, `read_only`, `cap_drop=ALL`, `no-new-privileges`, giới hạn 32 PID / 128 MiB / 0,5 CPU, tmpfs `noexec` (bằng chứng [evidence/cp5-p3-sandbox.txt](../evidence/cp5-p3-sandbox.txt)). gVisor chỉ khả dụng khi chạy trên Linux thật — chưa kiểm chứng.
- **Sandbox-runner mount Docker socket**: phù hợp môi trường lab riêng, không dùng cho hạ tầng dùng chung.
- **Virtual key `agent` đã chi ~96% ngân sách 1 USD** (0,9565 USD ngày 17/12/2026) do chạy bộ test 5 lần trong quá trình phát triển; `make up` từ máy trống sẽ tự tạo key mới với ngân sách riêng nên không ảnh hưởng khi chấm lại.
- **Chưa chạy thử tải/chaos** (kịch bản rubric cộng điểm) và alert `ChatLatencyHigh` mới nạp, chưa có kịch bản kích hoạt chủ động (threshold p95 > 45s chưa từng bị vượt).
- **Ảnh chụp Grafana/Langfuse đã đính kèm `submission/`**: `grafana-dashboard.png` (14 panel đầy trang), `langfuse-traces.png` (danh sách 83 trace `agent-chat`), `langfuse-trace-detail.png` (chi tiết trace có span `CHAT` + `TOOL:*`); số liệu kèm bằng chứng text trong `evidence/` (cp6-observability.txt, cp6-alert-toggle.txt, report-snapshot.md).

## 11. Đóng góp từng thành viên (đối chiếu `git log`)

| Thành viên | Vai trò phụ trách | Phạm vi đóng góp chính | Số commit / PR |
|---|---|---|---|
| Nguyễn Phi Hoàng (MSSV 2A202603952) · P1 Platform + Observability | Trùm hạ tầng | Compose, mạng, volume, `make up`, secret/env, Prometheus/SLO, Grafana, Langfuse | 8+ commit (CP1: 13/13 từ máy trống) |
| Trương Thị Thu Hà (MSSV 2A202603780) · P2 Data / Lakehouse | Trùm dữ liệu | Seed, Debezium/Kafka, Airflow 2 DAG, Delta, contract, Qdrant | 9 commit / PR #1 |
| Chu Quang Linh (MSSV 2A202603809) · P3 Gateway / Tools | Gateway / Tools | LiteLLM, JWT/RBAC, 3 MCP server, idempotency, A2A, sandbox-runner | 3 commit / merge P3 |
| Đỗ Việt Anh (MSSV 2A202603973) · P4 Agent + Tích hợp / Báo cáo | Trùm agent | `agent-api`, Postgres checkpointer, HITL, prompt injection guard, `run_acceptance.py`, demo & báo cáo | 2 commit / merge P4 |
| Haiduongcable · Tài liệu & sơ đồ | Tài liệu | Sơ đồ tổng quan, README, embedding serving | 7 commit |

# P3 · Gateway, công cụ, A2A và sandbox

Phạm vi theo [phân chặng](../guides/PHASES.md) gồm CP4 và sandbox của CP5. Các phép thử P3 dùng Docker Compose, Python 3.12 và Make. Kích hoạt môi trường Python riêng trước khi chạy các lệnh sau ở thư mục gốc.

```sh
python -m pip install -r tests/requirements-p3.txt
make init
make models
make up
make verify-p3
python -m pytest -q services/gateway/tests
```

`make init` sinh bí mật trong `.env`. Để tổng hợp bằng mô hình thật, đặt `LLM_API_KEY` và `LLM_MODEL` của nhà cung cấp trong `.llm.env` trước khi chạy `make up`. Chỉ LiteLLM đọc tệp này. Kiểm tra quyền, embedding và sandbox chạy được khi chưa có khóa nhà cung cấp.

Trên **lab riêng**, chạy thêm `python scripts/verify_gateway.py --fixtures` để kiểm tra ghi đồng thời, quyền tài liệu và JWT của research-agent. Lệnh tạo khách, yêu cầu ERP và hai điểm Qdrant tạm, rồi xóa đúng các bản ghi thử. Nó tạo collection `docs` nếu chưa có và giữ collection sau khi chạy. CDC có thể quan sát các thao tác này. Tránh chạy cùng lúc với bài đo pipeline hoặc lượt nạp tài liệu.

## Đường đi của yêu cầu

```mermaid
flowchart LR
    A[Agent API của P4] -->|virtual key + JWT| L[LiteLLM /mcp]
    L --> D[mcp-data]
    L --> K[mcp-knowledge]
    L --> W[mcp-actions]
    D -->|đọc| PG[(Postgres)]
    D -->|Gold và lineage| P[Pipeline của P2]
    W -->|INSERT| PG
    K -->|embed| L
    K -->|lọc min_role| Q[(Qdrant docs)]
    A -->|A2A_TOKEN| R[research-agent]
    R -->|JWT 120 giây| K
    R -->|llm| L
    A -->|SANDBOX_TOKEN| S[sandbox-runner]
    S -->|Docker socket| T[Python tạm thời, không mạng]
```

| Dịch vụ | Địa chỉ nội bộ | Giao tiếp |
|---|---|---|
| LiteLLM | `litellm:4000` | Host 28108, `/v1` và `/mcp`. Dùng virtual key của agent cho P4. |
| mcp-data | `mcp-data:28112` | `describe_dataset`, `read_crm`, `read_erp`, `query_gold`, `get_lineage` |
| mcp-knowledge | `mcp-knowledge:28113` | `search_documents`, `get_document` |
| mcp-actions | `mcp-actions:28114` | `create_credit_request` với khóa 8–80 ký tự |
| research-agent | `research-agent:28111` | Card công khai tại `/.well-known/agent-card.json`, JSON-RPC `message/send` tại `/` |
| sandbox-runner | `sandbox-runner:28110` | Chỉ trong Docker, `POST /run` và `GET /probe` |

**P1** có thể scrape `/metrics` trên các dịch vụ P3 qua `agents-net`. LiteLLM dùng `/metrics/`. Các bộ đếm chính là `day28_mcp_calls_total`, `day28_a2a_tasks_total` và `day28_sandbox_runs_total`. Kiểm tra sức khỏe bằng `/health`. Chỉ runner được mount Docker socket. Quyền này cho phép điều khiển Docker host nếu runner bị chiếm, nên chỉ dùng trong lab riêng.

**P2** cần đưa `doc_id`, `min_role`, `category`, `title` và `content` vào payload của `docs` (cosine, 384 chiều). Với multilingual-e5-small, phía truy vấn dùng tiền tố `query: `, phía nạp nên dùng `passage: `. Tài liệu về trần hạn mức cần có mức `viewer` để research-agent đọc được. Bộ lọc quyền áp dụng ngay tại Qdrant cho cả truy vấn vector và đọc theo mã.

`PIPELINE_URL` mặc định là `http://pipeline:28116`. MCP gọi `/facts/{account_id}` và `/gold/region_summary` với bearer `PIPELINE_TOKEN`. Cả hai cần trả `gold_version` cùng dữ liệu của phiên bản đó. Khi P4 gọi `query_gold` không có mã khách, MCP lấy `gold_version` từ `/publication` rồi đọc tối đa 200 dòng cùng phiên bản từ `serving.account_features` theo `account_id`. Hai cột này cần có trong bảng phục vụ. Lineage đi qua `/lineage/events?limit=...`.

**P4** giữ cấu hình [tích hợp Agent](INTEGRATION-P4.md), có thể đặt `MCP_SERVER_NAMES=data,knowledge,actions`. Chuyển JWT qua `x-mcp-<name>-authorization`. Mỗi server xác thực độc lập, JWT sai trả HTTP 401, vai trò lạ trả 403 và thiếu quyền gọi tool trả MCP `isError=true` kèm `403 Forbidden`. Agent API từ chối ghi trực tiếp qua `/tools/call`. Luồng hội thoại gọi actions sau khi người dùng duyệt. Theo hợp đồng lab, gọi riêng MCP actions bằng JWT analyst/admin hợp lệ vẫn có quyền ghi. Việc duyệt được kiểm soát ở Agent API, MCP chưa xác thực bằng chứng duyệt riêng.

## Bằng chứng

- [CP4](../evidence/cp4-gateway.txt) kiểm tra trên dịch vụ thật với dữ liệu tạm.
- [Sandbox](../evidence/cp5-p3-sandbox.txt) kiểm tra container con trên Docker Desktop.
- [Kiểm thử Python](../evidence/p3-tests.txt) gồm kiểm thử giả lập cho pipeline, tổng hợp A2A và bộ chạy acceptance. CP7 cần chạy lại với dữ liệu và mô hình thật.

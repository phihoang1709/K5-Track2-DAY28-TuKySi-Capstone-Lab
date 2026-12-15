# Kịch bản Demo End-to-End (Rubric F · 12 điểm)

Kịch bản trình bày trực tiếp toàn bộ chuỗi dữ liệu -> lakehouse -> agent -> phân quyền/duyệt người -> quan sát theo đúng yêu cầu [RUBRIC.md](../RUBRIC.md#L10).

## Chuẩn bị trước khi demo (2 phút)
1. Đảm bảo toàn bộ 22 container đang chạy khỏe:
   ```bash
   make status
   ```
2. Mở sẵn 3 tab trình duyệt:
   - Grafana (`http://127.0.0.1:28105`) — chọn dashboard `vin-day28` (>= 12 panels)
   - Langfuse (`http://127.0.0.1:28109`) — màn hình Traces
   - Airflow (`http://127.0.0.1:28102`) — màn hình DAG `cdc_to_bronze -> publish`

## Các bước trình diễn trực tiếp (~5 phút)

### Chặng 1: Đổi nguồn CRM -> CDC -> Gold tăng version
1. Xem phiên bản Gold hiện tại:
   ```bash
   curl -s -H "Authorization: Bearer $PIPELINE_TOKEN" http://127.0.0.1:28116/publication | jq
   ```
2. Cập nhật `credit_vnd` của một khách hàng mẫu (ví dụ `C-1001`) trong `crm.accounts` (hoặc chạy tự động qua `python scripts/demo_e2e.py`).
3. Chỉ cho giảng viên thấy:
   - Debezium đẩy sự kiện sang Kafka topic `vin.crm.accounts`.
   - Airflow DAG chạy chu kỳ 1 phút (`bronze -> silver -> contract -> gold -> publish`), `gold_version` trong `/publication` và `serving.account_features` tăng lên.

### Chặng 2: Hỏi Agent (Grounded + Gold Version)
- Gọi `POST /chat` với JWT `analyst`:
  > *"Cho biết hạn mức CRM, doanh thu xác nhận ở Gold và gold_version hiện tại của C-1001."*
- Chỉ ra:
  - Agent gọi `read_crm`, `query_gold`, `get_lineage`.
  - Số hạn mức phản ánh giá trị **vừa cập nhật**, kèm đúng `gold_version` mới.

### Chặng 3: Tạo yêu cầu nâng hạn mức & Duyệt người (HITL + RBAC 2 lớp)
1. Gọi `POST /chat` với JWT `analyst`:
   > *"Tạo yêu cầu nâng hạn mức 420000000 VND cho C-1001, lý do mở rộng đơn hàng quý mới."*
   - Hệ thống trả `status: "approval_required"`, chưa ghi dòng nào vào `erp.credit_requests`.
2. Thử duyệt bằng JWT **`viewer`** (`POST /chat/resume`):
   - Trả về **HTTP 403 Forbidden**; metric `day28_agent_tool_denied_total` tăng.
3. Duyệt bằng JWT **`analyst`** (`POST /chat/resume`):
   - Trả về `status: "done"` cùng mã yêu cầu `R-<số>`.
   - Đối chiếu Postgres `erp.credit_requests`: đúng **1 dòng** `submitted`.
4. (Nếu đủ thời gian) Gửi lại cùng yêu cầu -> cùng mã `R-<số>`, ERP vẫn chỉ có 1 dòng (idempotent).

### Chặng 4: Kiểm chứng an toàn & Quan sát (Observability)
1. Mở Langfuse UI lọc theo `sessionId = analyst:<thread_id>`:
   - Chỉ ra trace `agent-chat`, các span `CHAT` và `TOOL:*` (không có mật khẩu/khóa/JWT).
   - Mở trace phía LiteLLM khớp thời điểm/traceparent.
2. Mở Grafana dashboard:
   - Chỉ ra Target UP (10/10), `gold_version` vừa tăng, latency p95, tool call counts và `tool_denied` vừa tăng từ lượt `viewer`.

## Chạy tự động toàn bộ kịch bản
```bash
python scripts/demo_e2e.py --account-id C-1001
```
Nếu muốn giữ nguyên dữ liệu CRM hiện tại (không `UPDATE`):
```bash
python scripts/demo_e2e.py --skip-crm-update
```

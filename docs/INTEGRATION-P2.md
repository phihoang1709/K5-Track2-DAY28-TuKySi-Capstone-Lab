# Phần P2 · Dữ liệu và lakehouse

Phụ trách: Trương Thị Thu Hà ([TruongThuHa](https://github.com/TruongThuHa)). Phạm vi: CP2, CP3, rubric mục B.

## 1. Đường đi của dữ liệu

```
Postgres (crm, erp) ──Debezium──▶ Kafka vin.* ──bronze──▶ Bronze ──silver──▶ Silver ──contract──▶ Gold ──publish──▶ serving.account_features
                                                                                        │                            + manifests/latest.json
                                                                                        └─ vi phạm: HTTP 422, Gold đứng yên, ghi quarantine/
data/docs/*.json ──docs_bronze──▶ docs_silver ──▶ docs_contract ──▶ docs_embed (LiteLLM `embed`) ──▶ Qdrant `docs`
```

Airflow chỉ gọi HTTP, không cầm dữ liệu: `day28_pipeline` mỗi phút, `day28_documents` mỗi 10 phút.

| Thư mục | Nội dung |
|---|---|
| `services/pipeline/app/` | API và chín bước xử lý |
| `services/pipeline/contract.yaml` | 23 kiểm tra (18 cho số liệu, 5 cho tài liệu) |
| `services/pipeline/tools/` | `generate.py` sinh dữ liệu theo seed, `setup.py` nạp dữ liệu và đăng ký Debezium |
| `infra/airflow/dags/` | Hai DAG |
| `data/docs/` | 44 tài liệu chính sách |
| `tests/p2/`, `scripts/verify_data.py` | Bộ tự kiểm, chạy bằng `make verify-data` |

## 2. Định nghĩa số liệu (cả nhóm dùng chung)

- **Đơn xác nhận** = đơn có trạng thái `confirmed` hoặc `paid`. Đơn `paid` là đơn đã xác nhận và đã trả tiền, bỏ ra ngoài thì doanh thu bị thiếu. Đơn `draft` không tính.
- **`confirmed_total_vnd`** = tổng `amount_vnd` của các đơn xác nhận.
- **`open_requests`** = số yêu cầu hạn mức còn ở trạng thái `submitted`.
- **`requested_vnd`** = hạn mức **mới** đề nghị, không phải phần tăng thêm (DOC-CREDIT-05).
- **`gold_version`** = phiên bản Delta của `gold/account_facts` đang công bố. Chỉ tăng khi số liệu thật sự đổi. **Bản đầu tiên là `0`**: trong Python `0` là giá trị sai, nên so sánh bằng `is None`, đừng viết `if not gold_version`.

## 3. Các phần khác dùng thế nào

**P3 (MCP)**, gọi `http://pipeline:8000`, bearer `PIPELINE_TOKEN`:

| Cần gì | Gọi gì |
|---|---|
| `query_gold(account_facts, account_id)` | `GET /facts/{account_id}`: có sẵn `gold_version` trong JSON; không có khách thì 404 |
| `query_gold(account_facts)` không kèm mã khách | `GET /gold/account_facts?limit=50`: danh sách, mỗi dòng có `gold_version` (bộ test của P4 gọi kiểu này) |
| `query_gold(region_summary)` | `GET /gold/region_summary`, phiên bản lấy ở `GET /publication` |
| `get_lineage(limit)` | `GET /lineage/events?limit=` |
| `search_documents`, `get_document` | Qdrant collection `docs`: 384 chiều, cosine. Payload: `doc_id`, `title`, `category`, `min_role`, `content`. Có index cho `doc_id`, `category`, `min_role` |

Câu hỏi đưa thẳng vào `embed`, không cần tiền tố `query:`. Đã so 12 câu hỏi, có hay không có tiền tố đều đúng nhóm tài liệu 9/12.

**P1 (Prometheus, SLO)**: scrape `pipeline:8000/metrics` (không cần token). Đo độ tươi bằng nhịp tim `day28_pipeline_last_ok_timestamp_seconds{step="bronze"}`, không dùng `day28_pipeline_published_seconds`, vì lúc không có dữ liệu mới thì Gold không công bố lại và alert sẽ báo sai.

**P4**: `docs/DEMO-SCRIPT.md` chạy được với `C-1001`. Khách này thuộc phân khúc enterprise, trần 10 tỷ.

## 4. Thay đổi ở file chung

- `compose.yml`: thêm 7 service. Healthcheck Postgres chuyển sang TCP (`-h 127.0.0.1`), vì khi init chạy dở Postgres đã nhận kết nối socket và các service khác khởi động quá sớm. Thêm `max_slot_wal_keep_size=2GB`.
- `scripts/litellm_keys.py`: thêm khóa `pipeline`. Sửa lỗi `make up` lần hai hỏng với `AttributeError: 'str' object has no attribute 'get'` (`/key/list` mặc định chỉ trả mã băm).
- `scripts/wait_ready.py`: chờ thêm các service dữ liệu. `scripts/wait_data.py` (mới): chờ Gold đầu tiên và nạp tài liệu, để `make test` chạy được ngay sau `make up`.
- `Makefile`: `up` có `--build`, vì không có nó thì kéo code mới về vẫn chạy image cũ.

Ai đã có `.env` cũ: chạy `make up`, script tự thêm ba biến mới và giữ nguyên biến cũ. Không cần xóa volume.

## 5. Vận hành

- **Xem DAG**: http://127.0.0.1:28102, tài khoản `admin`, mật khẩu là `AIRFLOW_ADMIN_PASSWORD` trong `.env`.
- **`contract_check` đỏ**: đúng thiết kế. Báo cáo nằm ở `lake/contracts/cdc/latest.json`, dòng vi phạm ở `lake/quarantine/contract/`. Sửa dữ liệu nguồn, lượt sau tự xanh.
- **Bronze báo `cần đọc từ offset … nhưng Kafka chỉ còn …`**: volume Kafka bị xóa trong khi volume MinIO còn. Pipeline cố ý dừng thay vì đoán. Dựng lại từ đầu bằng `make down && make up` (mất dữ liệu đang có).
- **Đổi bộ dữ liệu**: đặt `DATA_SEED=<số>` trong `.env`, rồi `make down && make up`.

## 6. Giới hạn đã biết

- Mỗi topic một phân vùng, pipeline chạy từng bước một. Đủ cho lab, chưa dùng cho lượng dữ liệu lớn.
- Silver tính lại từ toàn bộ Bronze mỗi lượt. Đơn giản và luôn đúng, nhưng chậm dần khi Bronze lớn lên.
- `lineage/` và `contracts/` không tự dọn file cũ.

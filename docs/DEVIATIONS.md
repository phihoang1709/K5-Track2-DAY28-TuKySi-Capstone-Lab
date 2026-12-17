# Chênh lệch so với đặc tả (ghi trung thực theo rubric F)

## minio: `pgsty/silo` thay cho `minio/minio`

- `docs/SERVICES.md` ghi "image S3-compatible bất kỳ ghim phiên bản" — vẫn đúng đặc tả, ghi rõ để chấm:
- **Lý do**: MinIO ngừng phát hành community edition (source-only từ 10/2025), GitHub repo `minio/minio` archive 25/4/2026, image `minio/minio` bị **gỡ khỏi Docker Hub ~9–12/9/2026** (pull access denied), `quay.io/minio/minio` từ chối anonymous từ 24/9/2026. Không còn đường pull hợp lệ cho image gốc.
- **Thay thế**: `pgsty/silo:RELEASE.2026-11-12T00-00-00Z` — fork AGPL-3.0 của MinIO server (Pigsty), giữ nguyên lệnh `server /data`, env `MINIO_ROOT_USER/MINIO_ROOT_PASSWORD`, cổng 9000/9001, S3 API và định dạng dữ liệu trên đĩa; vẫn được vá CVE sau khi MinIO archive (sửa CVE-2025-62506 mà bản cuối minio/minio không có).
- **Client**: `pgsty/mc` (fork của minio/mc, cùng CLI `mc`), ghim digest `sha256:a06865b0188e26e91e710f38ade6025c71de209a90035607822f1518f949e6b9` (image chỉ có tag `latest`).
- Kiểm chứng thực tế ngày 15/12/2026: pull thành công, bucket init chạy được — xem `evidence/cp1-core.txt`.

## vllm-embedding: `intfloat/multilingual-e5-small` thay cho `paraphrase-multilingual-MiniLM-L12-v2`

- **Lý do**: model ví dụ trong `docs/SERVICES.md` có `max_position_embeddings=128`, mâu thuẫn với chính flag bắt buộc `--max-model-len 512` của đặc tả (vLLM từ chối khởi động). `multilingual-e5-small` thỏa cả hai điều kiện đặc tả: 384 chiều, max position 512, đa ngôn ngữ (tiếng Việt tốt hơn MiniLM).
- Kiểm chứng: container healthy, `POST /v1/embeddings` qua alias `embed` trả đúng 384 chiều — xem `evidence/cp1-core.txt`.

## Alias `llm`: `openrouter/anthropic/claude-haiku-4.5` (slug ví dụ đã hết hạn)

- **Lý do**: slug Haiku lớp cũ do OpenRouter ngừng serve (12/2026): "no provider serves this model anymore". Haiku 4.5 là(slug Haiku hạng nhỏ-rẻ hiện tại, đúng gợi ý "hạng Haiku" của đặc tả: tool calling, tiếng Việt, context lớn.
- Kiểm chứng: chat qua alias `llm` HTTP 200, trả lời tiếng Việt; chi phí ~0.0005 USD/lệnh.

## register-cdc: dùng image `day28-pipeline` thay cho image Debezium Connect

- **Lý do**: ngoài đăng ký connector, bước này còn nạp dữ liệu mẫu và chờ snapshot vào đủ Kafka, nên cần Python và `psycopg`. Nhờ vậy `pipeline` chỉ khởi động khi nguồn đã đủ dòng.
- Kiểm chứng: `register-cdc` thoát mã 0, connector `RUNNING` — xem `evidence/cp2-cp3-data.txt`.

## Quan sát (CP6): target thứ 10 của Prometheus là Grafana, không phải Qdrant/MinIO

- **Lý do**: config Prometheus không đọc được biến môi trường từ `.env`, trong khi `/metrics` của Qdrant và MinIO yêu cầu API key. Ghim key vào `infra/prometheus/prometheus.yml` = lộ bí mật trong repo công khai (trừ điểm nặng). Grafana expose `/metrics` không cần xác thực nên được chọn làm target thứ 10.
- Bộ 10 target: prometheus (self), agent-api, litellm, pipeline, mcp-data, mcp-knowledge, mcp-actions, research-agent, sandbox-runner, grafana.

## Langfuse: tự tạo tổ chức/project/key khi khởi động (`LANGFUSE_INIT_*`)

- **Lý do**: rubric E cần trace thật từ `agent-api`, nhưng cách thường yêu cầu vào UI tạo project rồi copy key về `.env` thủ công — dễ quên khi dựng từ máy trống. Compose nạp `LANGFUSE_INIT_PROJECT_PUBLIC_KEY/SECRET_KEY` (sinh bởi `scripts/init_env.py`, tiền tố `pk-lf-`/`sk-lf-`), langfuse-web tự khởi tạo org/project/user, và `agent-api` dùng ngay cặp key đó; không còn bước thủ công.

## mem_limit thấp hơn bảng gợi ý cho ClickHouse/Langfuse

- **Lý do**: `docs/SERVICES.md` ghi ClickHouse 3 GiB "(có thể giảm)", langfuse-web 3 GiB, worker 1,5 GiB. Lab chỉ có trace của một nhóm nên đặt 2 GiB / 2 GiB / 1 GiB để vừa Docker Desktop 12 GiB RAM. Đổi lại nếu ghi trace số lượng lớn, tăng các giá trị này trong `compose.yml`.

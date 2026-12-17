# Build từ thư mục services/ để gói `pipeline` giữ nguyên tên khi import
FROM python:3.12-slim
WORKDIR /srv
COPY pipeline/requirements.txt /srv/
RUN pip install --no-cache-dir -r requirements.txt
COPY pipeline /srv/pipeline
USER 10001
CMD ["uvicorn", "pipeline.app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

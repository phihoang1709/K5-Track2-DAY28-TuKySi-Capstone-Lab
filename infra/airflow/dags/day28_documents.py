"""Tài liệu: JSON → Bronze → Silver → kiểm hợp đồng → embedding → Qdrant. Mỗi 10 phút một lượt."""
from datetime import datetime, timedelta

from airflow.decorators import dag
from airflow.operators.python import PythonOperator, ShortCircuitOperator

from day28_common import has_work, run_step


@dag(schedule="*/10 * * * *", start_date=datetime(2026, 1, 1), catchup=False, max_active_runs=1, tags=["day28"],
     default_args={"retries": 5, "retry_delay": timedelta(seconds=30)})     # lần dựng đầu: chờ khóa LiteLLM được cấp
def day28_documents():
    first = ShortCircuitOperator(task_id="docs_to_bronze", python_callable=has_work, op_args=["docs_bronze"])
    for task_id, step in (("docs_to_silver", "docs_silver"), ("docs_contract_check", "docs_contract"),
                          ("docs_to_qdrant", "docs_embed")):
        task = PythonOperator(task_id=task_id, python_callable=run_step, op_args=[step])
        first >> task
        first = task


day28_documents()

"""Số liệu: Kafka → Bronze → Silver → kiểm hợp đồng → Gold → công bố. Mỗi phút một lượt."""
from datetime import datetime, timedelta

from airflow.decorators import dag
from airflow.operators.python import PythonOperator, ShortCircuitOperator

from day28_common import has_work, run_step


@dag(schedule="* * * * *", start_date=datetime(2026, 1, 1), catchup=False, max_active_runs=1, tags=["day28"],
     default_args={"retries": 2, "retry_delay": timedelta(seconds=10)})
def day28_pipeline():
    first = ShortCircuitOperator(task_id="cdc_to_bronze", python_callable=has_work, op_args=["bronze"])
    for task_id, step in (("bronze_to_silver", "silver"), ("contract_check", "contract"),
                          ("silver_to_gold", "gold"), ("publish", "publish")):
        task = PythonOperator(task_id=task_id, python_callable=run_step, op_args=[step])
        first >> task
        first = task


day28_pipeline()

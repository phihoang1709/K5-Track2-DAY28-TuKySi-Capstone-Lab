"""Airflow chỉ GỌI pipeline qua HTTP, không cầm dữ liệu."""
import os

import requests
from airflow.exceptions import AirflowFailException


def run_step(step: str, run_id: str) -> dict:      # run_id do Airflow tự điền
    r = requests.post(f"{os.environ['PIPELINE_URL']}/steps/{step}", json={"airflow_run_id": run_id},
                      headers={"Authorization": f"Bearer {os.environ['PIPELINE_TOKEN']}"}, timeout=600)
    print(f"{step}: HTTP {r.status_code} {r.text[:2000]}")
    if r.status_code == 422:      # dữ liệu sai hợp đồng: thử lại bao nhiêu lần cũng vẫn sai, phải có người sửa nguồn
        raise AirflowFailException(f"dữ liệu vi phạm hợp đồng: {r.json()['failed']}")
    r.raise_for_status()          # lỗi khác (mạng, kho tạm hỏng): để Airflow thử lại
    return r.json()


def has_work(step: str, run_id: str) -> bool:
    """Có dữ liệu mới, hoặc còn dữ liệu cũ chưa lên tới đích vì lượt trước hỏng giữa chừng."""
    result = run_step(step, run_id)
    return result["changed"] or result["pending"]

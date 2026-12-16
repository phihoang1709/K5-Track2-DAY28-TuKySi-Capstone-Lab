"""Run inside sandbox-runner with docker compose exec -T sandbox-runner python -."""

import datetime
import os
from contextlib import closing

import docker
import requests


def main():
    print(datetime.datetime.now(datetime.UTC).isoformat())
    base = "http://localhost:28110"
    headers = {"Authorization": "Bearer " + os.environ["SANDBOX_TOKEN"]}
    assert requests.get(base + "/probe", timeout=5).status_code == 401
    probe = requests.get(base + "/probe", headers=headers, timeout=5).json()
    print("PASS authenticated probe", probe)
    assert (
        requests.post(
            base + "/run", headers=headers, json={"code": "pass", "image": "other"}, timeout=5
        ).status_code
        == 422
    )
    print("PASS image override rejected")

    def run(code):
        response = requests.post(base + "/run", headers=headers, json={"code": code}, timeout=20)
        response.raise_for_status()
        result = response.json()
        assert result["runtime"] == probe["runtime"]
        return result

    calculation = run("import os; print(os.getuid(), sum(range(1,101)))")
    assert calculation["stdout"].strip() == "65534 5050" and calculation["exit_code"] == 0
    print("PASS uid and sum(1..100)", calculation)
    network = run("import socket; socket.create_connection(('192.0.2.1', 80), timeout=1)")
    assert network["exit_code"] != 0 and "Network is unreachable" in network["stderr"]
    print("PASS no egress", network["stderr"].strip().splitlines()[-1])
    write = run("open('/var/tmp/probe', 'w')")
    assert write["exit_code"] != 0 and "Read-only file system" in write["stderr"]
    print("PASS root filesystem", write["stderr"].strip().splitlines()[-1])
    output = run("import sys; print('a'*5000); print('b'*3000, file=sys.stderr)")
    assert len(output["stdout"]) == 4000 and len(output["stderr"]) == 2000
    print("PASS output limits 4000/2000")
    timeout = run("import time; time.sleep(30)")
    assert timeout["timed_out"] and timeout["exit_code"] == 137
    print("PASS timeout", timeout)
    with closing(docker.from_env()) as client:
        assert not client.containers.list(all=True, filters={"label": "vin-day28.sandbox=true"})
    print("PASS no child containers left")
    metrics = requests.get(base + "/metrics", timeout=5).text
    assert "day28_sandbox_runs_total" in metrics
    print("PASS metrics")


if __name__ == "__main__":
    main()

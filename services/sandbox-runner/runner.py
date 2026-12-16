"""Only this internal service has the Docker socket. Children receive no mounts or secrets."""

import hmac
import os
import time
from contextlib import closing
from threading import BoundedSemaphore

import docker
from docker.types import LogConfig
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest
from pydantic import BaseModel, ConfigDict, Field
from requests.exceptions import RequestException

IMAGE = "python:3.12-slim"
TIMEOUT = 10
slots = BoundedSemaphore(2)
runs = Counter("day28_sandbox_runs_total", "Ephemeral executions", ["outcome"])
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


class Program(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=8000, pattern=r"^[^\x00]+$")


@app.middleware("http")
async def authenticate(request: Request, call_next):
    if request.url.path not in {"/health", "/metrics"}:
        expected = os.environ.get("SANDBOX_TOKEN")
        supplied = request.headers.get("authorization", "")
        if not expected or not hmac.compare_digest(supplied.encode(), f"Bearer {expected}".encode()):
            return JSONResponse({"detail": "Unauthorized"}, status_code=401)
    return await call_next(request)


@app.get("/health")
def health():
    with closing(docker.from_env(timeout=2)) as client:
        client.ping()
        client.images.get(IMAGE)
    return {"status": "ok"}


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})


def runtime(info):
    return "runsc" if "runsc" in info["Runtimes"] else "runc"


@app.get("/probe")
def probe():
    with closing(docker.from_env(timeout=4)) as client:
        info = client.info()
        return {"kernel": info["KernelVersion"], "runtime": runtime(info)}


def execute(client, code):
    started = time.monotonic()
    child = client.containers.create(
        IMAGE,
        ["python", "-I", "-c", code],
        network_mode="none",
        read_only=True,
        cap_drop=["ALL"],
        security_opt=["no-new-privileges:true"],
        user="65534:65534",
        mem_limit="128m",
        memswap_limit="128m",
        nano_cpus=500_000_000,
        pids_limit=32,
        tmpfs={"/tmp": "rw,size=16m,noexec,nosuid,nodev,mode=1777"},
        runtime=runtime(client.info()),
        labels={"vin-day28.sandbox": "true"},
        log_config=LogConfig(type="json-file", config={"max-size": "128k", "max-file": "1"}),
    )
    timed_out = False
    try:
        child.start()
        deadline = time.monotonic() + TIMEOUT
        while True:
            child.reload()
            if not child.attrs["State"]["Running"]:
                break
            if time.monotonic() >= deadline:
                timed_out = True
                child.kill()
                child.wait(timeout=3)
                child.reload()
                break
            time.sleep(0.1)
        state = child.attrs["State"]
        return {
            "exit_code": 137 if timed_out else state["ExitCode"],
            "timed_out": timed_out,
            "stdout": child.logs(stdout=True, stderr=False).decode(errors="replace")[:4000],
            "stderr": child.logs(stdout=False, stderr=True).decode(errors="replace")[:2000],
            "oom_killed": state["OOMKilled"],
            "runtime": child.attrs["HostConfig"]["Runtime"],
            "seconds": round(time.monotonic() - started, 3),
        }
    finally:
        child.remove(force=True, v=True)


@app.post("/run")
def run(program: Program):
    if not slots.acquire(blocking=False):
        raise HTTPException(429, "Sandbox busy")
    outcome = "error"
    try:
        with closing(docker.from_env(timeout=5)) as client:
            result = execute(client, program.code)
        if result["timed_out"]:
            outcome = "timeout"
        elif result["exit_code"] == 0:
            outcome = "ok"
        return result
    except (docker.errors.DockerException, RequestException, OSError):
        raise HTTPException(503, "Sandbox unavailable") from None
    finally:
        slots.release()
        runs.labels(outcome).inc()

# Runtime Snapshot (2026-12-17T11:49:04.153294+00:00)

## 1. Docker Stats

```
NAME                            CPU %     MEM USAGE / LIMIT     MEM %
vin-day28-agent-api-1           0.12%     130.6MiB / 512MiB     25.51%
vin-day28-langfuse-web-1        0.60%     1018MiB / 2GiB        49.72%
vin-day28-pipeline-1            0.17%     104.9MiB / 2GiB       5.12%
vin-day28-mcp-actions-1         0.12%     55.51MiB / 384MiB     14.46%
vin-day28-sandbox-runner-1      18.54%    45.06MiB / 384MiB     11.74%
vin-day28-mcp-data-1            0.13%     57.87MiB / 384MiB     15.07%
vin-day28-research-agent-1      0.18%     61.77MiB / 384MiB     16.08%
vin-day28-mcp-knowledge-1       0.13%     54.97MiB / 384MiB     14.31%
vin-day28-langfuse-worker-1     1.51%     318.3MiB / 1GiB       31.08%
vin-day28-clickhouse-1          2.92%     670.5MiB / 2GiB       32.74%
vin-day28-airflow-scheduler-1   1.60%     397.7MiB / 1.758GiB   22.09%
vin-day28-airflow-1             0.06%     870.4MiB / 1.758GiB   48.36%
vin-day28-connect-1             0.70%     524MiB / 1.27GiB      40.31%
vin-day28-grafana-1             2.31%     325.3MiB / 512MiB     63.53%
vin-day28-kafka-1               1.01%     490.8MiB / 1.172GiB   40.90%
vin-day28-prometheus-1          0.26%     155.3MiB / 512MiB     30.34%
vin-day28-redis-1               0.54%     15.78MiB / 256MiB     6.16%
vin-day28-litellm-1             0.14%     1.115GiB / 2GiB       55.74%
vin-day28-postgres-1            0.62%     156.7MiB / 1GiB       15.30%
vin-day28-minio-1               0.01%     186.3MiB / 800MiB     23.29%
vin-day28-qdrant-1              0.20%     160.6MiB / 1GiB       15.68%
vin-day28-vllm-embedding-1      0.63%     4.03GiB / 5GiB        80.59%
oci-floci-ui-1                  0.00%     83.11MiB / 19.38GiB   0.42%
oci-floci-oci-1                 0.03%     108.2MiB / 19.38GiB   0.55%
```

## 2. Git Commits by Author

- ArsNeonci: 3
- Haiduongcable: 7
- TruongThuHa: 9
- phihoang1709: 8
- vietanh: 2

## Pipeline Publication (HTTP 200)
```json
{
  "gold_version": 5,
  "region_summary_version": 5,
  "published_at": "2026-12-17T11:23:06.430441+00:00",
  "cdc_delay_seconds": 44.8,
  "bronze_version": 5
}
```

## Pipeline Tables (HTTP 200)
```json
[
  {
    "table": "bronze/cdc",
    "version": 5,
    "rows": 2965
  },
  {
    "table": "bronze/documents",
    "version": 0,
    "rows": 44
  },
  {
    "table": "silver/accounts",
    "version": 0,
    "rows": 240
  },
  {
    "table": "silver/orders",
    "version": 0,
    "rows": 2400
  },
  {
    "table": "silver/credit_requests",
    "version": 5,
    "rows": 325
  },
  {
    "table": "silver/documents",
    "version": 0,
    "rows": 44
  },
  {
    "table": "gold/account_facts",
    "version": 5,
    "rows": 240
  },
  {
    "table": "gold/region_summary",
    "version": 5,
    "rows": 8
  }
]
```

## Prometheus Targets (HTTP 200)
```json
{
  "status": "success",
  "data": {
    "activeTargets": [
      {
        "discoveredLabels": {
          "__address__": "agent-api:28101",
          "__metrics_path__": "/metrics",
          "__scheme__": "http",
          "__scrape_interval__": "15s",
          "__scrape_timeout__": "10s",
          "job": "agent-api"
        },
        "labels": {
          "instance": "agent-api:28101",
          "job": "agent-api"
        },
        "scrapePool": "agent-api",
        "scrapeUrl": "http://agent-api:28101/metrics",
        "globalUrl": "http://agent-api:28101/metrics",
        "lastError": "",
        "lastScrape": "2026-12-17T11:48:56.273561007Z",
        "lastScrapeDuration": 0.001966821,
        "health": "up",
        "scrapeInterval": "15s",
        "scrapeTimeout": "10s"
      },
      {
        "discoveredLabels": {
          "__address__": "grafana:3000",
          "__metrics_path__": "/metrics",
          "__scheme__": "http",
          "__scrape_interval__": "15s",
          "__scrape_timeout__": "10s",
          "job": "grafana"
        },
        "labels": {
          "instance": "grafana:3000",
          "job": "grafana"
        },
        "scrapePool": "grafana",
        "scrapeUrl": "http://grafana:3000/metrics",
        "globalUrl": "http://grafana:3000/metrics",
        "lastError": "",
        "lastScrape": "2026-12-17T11:49:03.059474344Z",
        "lastScrapeDuration": 0.00682916,
        "health": "up",
        "scrapeInterval": "15s",
        "scrapeTimeout": "10s"
      },
      {
        "discoveredLabels": {
          "__address__": "litellm:4000",
          "__metrics_path__": "/metrics",
          "__scheme__": "http",
          "__scrape_interval__": "15s",
          "__scrape_timeout__": "10s",
          "job": "litellm"
        },
        "labels": {
          "instance": "litellm:4000",
          "job": "litellm"
        },
        "scrapePool": "litellm",
        "scrapeUrl": "http://litellm:4000/metrics",
        "globalUrl": "http://litellm:4000/metrics",
        "lastError": "",
        "lastScrape": "2026-12-17T11:48:53.783184345Z",
        "lastScrapeDuration": 0.013559703,
        "health": "up",
        "scrapeInterval": "15s",
        "scrapeTimeout": "10s"
      },
      {
        "discoveredLabels": {
          "__address__": "mcp-actions:28114",
          "__metrics_path__": "/metrics",
          "__scheme__": "http",
          "__scrape_interval__": "15s",
          "__scrape_timeout__": "10s",
          "job": "mcp-actions"
        },
        "labels": {
          "instance": "mcp-actions:28114",
          "job": "mcp-actions"
        },
        "scrapePool": "mcp-actions",
        "scrapeUrl": "http://mcp-actions:28114/metrics",
        "globalUrl": "http://mcp-actions:28114/metrics",
        "lastError": "",
        "lastScrape": "2026-12-17T11:49:00.546684767Z",
        "lastScrapeDuration": 0.001648259,
        "health": "up",
        "scrapeInterval": "15s",
        "scrapeTimeout": "10s"
      },
      {
        "discoveredLabels": {
          "__address__": "mcp-data:28112",
          "__metrics_path__": "/metrics",
          "__scheme__": "http",
          "__scrape_interval__": "15s",
          "__scrape_timeout__": "10s",
          "job": "mcp-data"
        },
        "labels": {
          "instance": "mcp-data:28112",
          "job": "mcp-data"
        },
        "scrapePool": "mcp-data",
        "scrapeUrl": "http://mcp-data:28112/metrics",
        "globalUrl": "http://mcp-data:28112/metrics",
        "lastError": "",
        "lastScrape": "2026-12-17T11:49:01.927507919Z",
        "lastScrapeDuration": 0.001917346,
        "health": "up",
        "scrapeInterval": "15s",
        "scrapeTimeout": "10s"
      },
      {
        "discoveredLabels": {
          "__address__": "mcp-knowledge:28113",
          "__metrics_path__": "/metrics",
          "__scheme__": "http",
          "__scrape_interval__": "15s",
          "__scrape_timeout__": "10s",
          "job": "mcp
```

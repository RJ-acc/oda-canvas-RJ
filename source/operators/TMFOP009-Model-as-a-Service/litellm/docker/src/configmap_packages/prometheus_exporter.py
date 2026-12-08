#promethes_exporter.py
#!/usr/bin/env python3

import os
for var in (
    "PROMETHEUS_DISABLE_PROCESS_COLLECTOR",
    "PROMETHEUS_DISABLE_PLATFORM_COLLECTOR",
    "PROMETHEUS_DISABLE_GC_COLLECTOR",
):

    os.environ.setdefault(var, "1")


import time
import psycopg2
from psycopg2.extras import RealDictCursor
from prometheus_client import CollectorRegistry, Gauge, start_http_server

#Config 

POLL_SEC    = int(os.getenv("POLL_SEC", "15"))
PORT        = int(os.getenv("SIDECAR_METRICS_PORT", "9103"))
DB_URL      = os.environ["DATABASE_URL"]
TIME_WINDOW = os.getenv("TIME_WINDOW", "1 day")        
DEBUG       = os.getenv("EXPORTER_DEBUG", "false").lower() == "true"

def log(msg: str) -> None:
    if DEBUG:
        print(f"[exporter] {msg}", flush=True)

#Prometheus registry & custom metrics
registry = CollectorRegistry()

REQS = Gauge(
    "ai_gateway_requests_total",
    "Total requests by model/status",
    ["model", "status"],
    registry=registry,
)
TOKENS = Gauge(
    "ai_gateway_tokens_total",
    "Total tokens by model/type",
    ["model", "type"], 
    registry=registry,
)
COST = Gauge(
    "ai_gateway_cost_total_usd",
    "Total cost (USD) by model",
    ["model"],
    registry=registry,
)
LAST_OK = Gauge(
    "ai_gateway_export_last_success_unixtime",
    "Last successful export unix time",
    registry=registry,
)
ERRORS = Gauge(
    "ai_gateway_export_errors_total",
    "Exporter errors total",
    registry=registry,
)
WINDOW = Gauge(
    "ai_gateway_export_window_seconds",
    "Aggregation window in seconds",
    registry=registry,
)

#SQL helpers 
CANDIDATE_TABLES = [
    "LiteLLM_SpendLogs",
    "spend_logs",
    "spendlogs",
    "spendlog",
]

def detect_table(cur) -> str:
    cur.execute("SELECT relname FROM pg_class WHERE relkind='r';")
    names = [r["relname"] for r in cur.fetchall()]
    lmap  = {n.lower(): n for n in names}
    for cand in CANDIDATE_TABLES:
        if cand.lower() in lmap:
            return lmap[cand.lower()]
    raise RuntimeError(
        f"No spend-log table found (looked for {CANDIDATE_TABLES}); present tables: {names}"
    )

def q_requests(tbl: str) -> str:
    return f"""
        SELECT model,
               COALESCE(status, 'unknown') AS status,
               COUNT(*) AS c
        FROM "{tbl}"
        WHERE "startTime" >= NOW() - (%s::interval)
        GROUP BY model, status;
    """

def q_tokens(tbl: str) -> str:
    return f"""
        SELECT model,
               COALESCE(SUM(prompt_tokens),     0) AS prompt_tokens,
               COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
               COALESCE(SUM(total_tokens),      0) AS total_tokens
        FROM "{tbl}"
        WHERE "startTime" >= NOW() - (%s::interval)
        GROUP BY model;
    """

def q_cost(tbl: str) -> str:
    return f"""
        SELECT model,
               COALESCE(SUM(spend), 0) AS cost_usd
        FROM "{tbl}"
        WHERE "startTime" >= NOW() - (%s::interval)
        GROUP BY model;
    """

def q_cost(tbl: str) -> str:
    return f"""
        SELECT model,
               SUM(spend) AS cost_usd
        FROM "{tbl}"
        WHERE "startTime" >= NOW() - INTERVAL %s
        GROUP BY model;
    """

#Helpers 
def set_zero_series(models_seen: set[str]) -> None:
    """Emit a zero sample so Prometheus still creates the series."""
    if models_seen:
        return
    REQS.labels(model="none",  status="none").set(0)
    for t in ("prompt", "completion", "total"):
        TOKENS.labels(model="none", type=t).set(0)
    COST.labels(model="none").set(0)

def parse_window_seconds(win: str) -> int:
    win = win.strip().lower()
    if "minute" in win:
        return int(win.split()[0]) * 60
    if "hour" in win:
        return int(win.split()[0]) * 3600
    if "day" in win:
        return int(win.split()[0]) * 86400
    return 0


def main() -> None:
    start_http_server(PORT, registry=registry)
    WINDOW.set(parse_window_seconds(TIME_WINDOW))
    log(f"Exporter listening on :{PORT} (window={TIME_WINDOW}, poll={POLL_SEC}s)")

    table: str | None = None

    while True:
        try:
            with psycopg2.connect(DB_URL) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
                if table is None:
                    table = detect_table(cur)
                    log(f"Using spend-log table: {table}")

                models_seen: set[str] = set()

                #requests
                cur.execute(q_requests(table), (TIME_WINDOW,))
                for r in cur.fetchall():
                    REQS.labels(model=r["model"], status=r["status"]).set(r["c"])
                    models_seen.add(r["model"])

                #tokens 
                cur.execute(q_tokens(table), (TIME_WINDOW,))
                for r in cur.fetchall():
                    TOKENS.labels(model=r["model"], type="prompt"    ).set(r["prompt_tokens"])
                    TOKENS.labels(model=r["model"], type="completion").set(r["completion_tokens"])
                    TOKENS.labels(model=r["model"], type="total"     ).set(r["total_tokens"])
                    models_seen.add(r["model"])

                #cost
                cur.execute(q_cost(table), (TIME_WINDOW,))
                for r in cur.fetchall():
                    COST.labels(model=r["model"]).set(r["cost_usd"])
                    models_seen.add(r["model"])

                set_zero_series(models_seen)
                LAST_OK.set_to_current_time()
                log(f"OK - exported metrics for models: {sorted(models_seen) or ['none']}")

        except Exception as exc:
            ERRORS.inc()
            print(f"[exporter] ERROR: {exc}", flush=True)
            table = None  

        time.sleep(POLL_SEC)

if __name__ == "__main__":
    main()

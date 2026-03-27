"""
AIOps Brain — FastAPI Service
=============================
Ingests filtered error logs from Fluent Bit, runs TF-IDF + LogisticRegression
classification, correlates with live Prometheus metrics, and triggers automated
kubectl rollout restart when a critical anomaly is confirmed.

Target: log receipt → rollout restart command < 15 seconds end-to-end.
"""

import collections
import datetime
import json
import logging
import os
import threading
import time
from typing import Any, Dict, List, Optional

import numpy as np
import requests
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from kubernetes import client as k8s_client
from kubernetes import config as k8s_config
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline

# ─────────────────────────────────────────────────────────────────────────────
# Configuration (overridable via env vars)
# ─────────────────────────────────────────────────────────────────────────────
PROMETHEUS_URL = os.getenv("PROMETHEUS_URL", "http://localhost:9090")
REMEDIATION_COOLDOWN_SECS = int(os.getenv("REMEDIATION_COOLDOWN", "60"))
CRITICAL_CONFIDENCE_THRESHOLD = float(os.getenv("CRITICAL_CONFIDENCE", "0.75"))
REMEDIATION_TARGET_DEPLOYMENT = os.getenv("REMEDIATION_TARGET", "payment")
REMEDIATION_NAMESPACE = os.getenv("REMEDIATION_NAMESPACE", "default")

# ─────────────────────────────────────────────────────────────────────────────
# Logging
# ─────────────────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
)
logger = logging.getLogger("aiops-brain")

# ─────────────────────────────────────────────────────────────────────────────
# Training Data  (80 labelled log samples)
# Label 0 = Normal, Label 1 = Critical
# ─────────────────────────────────────────────────────────────────────────────
TRAINING_DATA: List[tuple] = [
    # ── Normal (0) ────────────────────────────────────────────────────────
    ("INFO: GET /api/products 200 OK 12ms", 0),
    ("INFO: User session created for user_id=4821", 0),
    ("DEBUG: Cache hit for cart:user:9912 TTL=3540s", 0),
    ("INFO: Payment processed successfully for order_id=ORD-20240315-001", 0),
    ("INFO: POST /api/checkout 200 OK 145ms", 0),
    ("DEBUG: Database query executed in 23ms rows=5", 0),
    ("INFO: Healthcheck /health 200 OK", 0),
    ("INFO: Cart updated user=1234 items=3", 0),
    ("INFO: Metrics scraped successfully from pod payment-abc", 0),
    ("DEBUG: Config loaded from /etc/config/app.yaml", 0),
    ("INFO: Scheduled job cleanup-sessions completed in 0.3s", 0),
    ("INFO: New connection from 10.244.0.1:52341", 0),
    ("DEBUG: JWT token validated for user_id=8821", 0),
    ("INFO: Response 200 OK for GET /api/orders", 0),
    ("INFO: Worker thread pool size 4 active 0 idle", 0),
    ("DEBUG: Redis ping OK latency=0.2ms", 0),
    ("INFO: Deployment payment scaled to 1 replicas", 0),
    ("INFO: SSL certificate renewed valid until 2025-12-01", 0),
    ("DEBUG: Outgoing request to inventory-service 200 OK", 0),
    ("INFO: Rate limiter 42/1000 requests used this minute", 0),
    ("INFO: Frontend serving index.html 200 OK", 0),
    ("DEBUG: Prometheus metrics endpoint scraped", 0),
    ("INFO: S3 object uploaded successfully receipts/2024/001.pdf", 0),
    ("INFO: Background task email-notify queued", 0),
    ("DEBUG: Connection pool 3/10 connections active", 0),
    ("INFO: Service mesh sidecar ready", 0),
    ("DEBUG: Trace span created for request_id=abc123", 0),
    ("INFO: Kubernetes readiness probe passed", 0),
    ("INFO: liveness probe payment-service is alive", 0),
    ("DEBUG: Auto-scaling evaluation CPU 30% no scale needed", 0),
    ("INFO: gRPC stream established to cart-service", 0),
    ("DEBUG: Feature flag new-checkout-flow is enabled", 0),
    ("INFO: Audit log admin accessed billing page", 0),
    ("DEBUG: Circuit breaker state CLOSED healthy", 0),
    ("INFO: Order confirmed email sent to customer", 0),
    ("INFO: API version v2 request routed successfully", 0),
    ("DEBUG: Memory usage 128MB of 512MB 25 percent", 0),
    ("INFO: Graceful shutdown initiated draining connections", 0),
    ("DEBUG: Batch job processed 1500 records in 2.1s", 0),
    ("INFO: Health status all 3 services operational", 0),

    # ── Critical (1) ──────────────────────────────────────────────────────
    ("ERROR: Database Timeout Exception Connection pool exhausted after 30000ms", 1),
    ("CRITICAL: Payment service OOM Out of Memory GC overhead limit exceeded", 1),
    ("Exception in thread main java.lang.NullPointerException at PaymentProcessor.java:89", 1),
    ("ERROR: FATAL Connection refused to database host postgres:5432 after 3 retries", 1),
    ("CRITICAL FAILURE Transaction rollback triggered 1547 affected orders", 1),
    ("ERROR: java.sql.SQLException Connection pool exhausted max=20 active=20 waiting=150", 1),
    ("Exception OOM Out of memory heap space exceeded triggering emergency GC", 1),
    ("ERROR: Payment gateway timeout after 30s circuit breaker OPEN", 1),
    ("CRITICAL: Disk I/O error on /data/payments write failed errno=28 No space left", 1),
    ("Exception DeadlockException payment DB transaction deadlock detected", 1),
    ("ERROR: Pod payment-service-abc crashed with exit code 137 OOM Killed", 1),
    ("CRITICAL: Downstream dependency failure inventory service returning 503", 1),
    ("ERROR: SSL certificate expired for payment.internal all HTTPS requests failing", 1),
    ("Exception in thread payment-worker-3 StackOverflowError", 1),
    ("ERROR: Kafka consumer lag critical 50000 messages behind payment events stuck", 1),
    ("CRITICAL: Memory leak detected in payment service heap growing 50MB per minute", 1),
    ("ERROR: Database replication lag 45 seconds read replicas returning stale data", 1),
    ("Exception ConnectionResetError upstream proxy closed connection during transaction", 1),
    ("CRITICAL: Security alert repeated authentication failures from 203.0.113.42", 1),
    ("ERROR: SIGKILL received payment pod terminated unexpectedly", 1),
    ("CRITICAL: Network partition detected payment service cannot reach cart service", 1),
    ("Exception TimeoutError Redis lock acquisition failed after 5000ms", 1),
    ("ERROR: Data corruption detected in payment_transactions table initiating rollback", 1),
    ("CRITICAL: CrashLoopBackOff payment pod restarted 5 times in last 10 minutes", 1),
    ("Exception ResourceExhausted gRPC server has no capacity for new requests", 1),
    ("ERROR: Payment service Fail to bind port 8080 address already in use", 1),
    ("CRITICAL: SLA breach p99 latency for /checkout is 8500ms threshold 2000ms", 1),
    ("Exception DatabaseException foreign key constraint violation on payments table", 1),
    ("ERROR: CPU throttling severe payment container throttled 78 percent of the time", 1),
    ("CRITICAL: Cascading failure 3 pods in payment deployment have died in 60 seconds", 1),
    ("ERROR: Fail to connect to Stripe API after 5 retries payments are down", 1),
    ("Exception javax.net.ssl.SSLHandshakeException payment gateway rejected certificate", 1),
    ("CRITICAL: OOM Killer invoked Linux kernel killed payment-service process PID 1", 1),
    ("ERROR: Database connection pool timeout all 50 connections in use", 1),
    ("Exception UncaughtException unhandled promise rejection in payment router", 1),
    ("CRITICAL: Health check failing for 120 seconds payment endpoint not responding", 1),
    ("ERROR: Write-ahead log corruption detected in PostgreSQL immediate restart required", 1),
    ("Exception TransactionConflict optimistic lock failure rate 85 percent on payment table", 1),
    ("CRITICAL: Alert FIRING HighErrorRate payment service error rate 45 percent threshold 5", 1),
    ("ERROR: CRITICAL Fail payment microservice unreachable from API gateway", 1),
]

# ─────────────────────────────────────────────────────────────────────────────
# Global state (protected by state_lock)
# ─────────────────────────────────────────────────────────────────────────────
state_lock = threading.Lock()
system_state: Dict[str, Any] = {
    "status": "healthy",           # healthy | degraded | critical | remediating
    "metrics": {
        "cpu_usage_percent": 0.0,
        "error_rate": 0.0,
        "prometheus_reachable": False,
        "last_prometheus_scrape": None,
    },
    "anomalies": collections.deque(maxlen=50),
    "remediations": collections.deque(maxlen=20),
    "last_remediation_at": None,
    "model_ready": False,
    "logs_received": 0,
    "logs_classified_critical": 0,
}

# ─────────────────────────────────────────────────────────────────────────────
# ML Model — TF-IDF + LogisticRegression
# Intentionally lightweight for CPU-only execution
# ─────────────────────────────────────────────────────────────────────────────
def train_model() -> Pipeline:
    texts = [t for t, _ in TRAINING_DATA]
    labels = [lbl for _, lbl in TRAINING_DATA]

    pipeline = Pipeline([
        (
            "tfidf",
            TfidfVectorizer(
                max_features=2000,
                ngram_range=(1, 3),      # unigrams + bigrams + trigrams
                sublinear_tf=True,       # log-scale TF → reduces impact of repeated terms
                analyzer="word",
                lowercase=True,
                token_pattern=r"(?u)\b\w+\b",
            ),
        ),
        (
            "clf",
            LogisticRegression(
                max_iter=500,
                C=1.0,
                class_weight="balanced", # compensate for any class imbalance
                solver="lbfgs",
                random_state=42,
            ),
        ),
    ])
    pipeline.fit(texts, labels)
    n_normal = labels.count(0)
    n_critical = labels.count(1)
    logger.info(
        "ML model trained — %d samples (%d normal, %d critical)",
        len(labels), n_normal, n_critical,
    )
    return pipeline


# ─────────────────────────────────────────────────────────────────────────────
# FastAPI App
# ─────────────────────────────────────────────────────────────────────────────
app = FastAPI(title="AIOps Brain", version="1.0.0", docs_url="/docs")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

ml_model: Optional[Pipeline] = None


# ─────────────────────────────────────────────────────────────────────────────
# Kubernetes Remediation
# ─────────────────────────────────────────────────────────────────────────────
def trigger_rollout_restart(deployment: str, namespace: str) -> bool:
    """
    Programmatically patches the deployment's pod template annotation to force
    a rolling restart — equivalent to `kubectl rollout restart deployment/<name>`.
    """
    try:
        try:
            k8s_config.load_kube_config()
            logger.info("Loaded kubeconfig from ~/.kube/config")
        except Exception:
            k8s_config.load_incluster_config()
            logger.info("Loaded in-cluster kubeconfig")

        apps_v1 = k8s_client.AppsV1Api()
        now_iso = datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")

        patch = {
            "spec": {
                "template": {
                    "metadata": {
                        "annotations": {
                            "kubectl.kubernetes.io/restartedAt": now_iso,
                            "aiops.remediation/trigger": "critical-log-detected",
                        }
                    }
                }
            }
        }
        apps_v1.patch_namespaced_deployment(
            name=deployment,
            namespace=namespace,
            body=patch,
        )
        logger.info(
            "✅ REMEDIATION SENT — kubectl rollout restart deployment/%s -n %s",
            deployment, namespace,
        )
        return True

    except Exception as exc:
        logger.error("❌ Remediation failed: %s", exc)
        return False


def handle_critical_alert(log_text: str, confidence: float, received_at: float):
    """Called in a daemon thread when RCA confirms a critical anomaly."""
    remediation_start = time.time()
    logger.warning(
        "🚨 TRIGGERING REMEDIATION — confidence=%.1f%% — log: %s",
        confidence * 100,
        log_text[:120],
    )

    success = trigger_rollout_restart(
        REMEDIATION_TARGET_DEPLOYMENT,
        REMEDIATION_NAMESPACE,
    )

    completed_at = time.time()
    end_to_end_ms = (completed_at - received_at) * 1000
    k8s_call_ms = (completed_at - remediation_start) * 1000

    # ── THE MONEY LOG — proves < 15s end-to-end ─────────────
    logger.info(
        "⏱️  LATENCY PROOF: Log received → rollout restart = %.1f ms  "
        "(k8s API call = %.1f ms)  |  TARGET < 15,000 ms  |  %s",
        end_to_end_ms,
        k8s_call_ms,
        "✅ WITHIN SLA" if end_to_end_ms < 15_000 else "⚠️  EXCEEDED SLA",
    )

    record = {
        "triggered_at": datetime.datetime.utcfromtimestamp(received_at).isoformat() + "Z",
        "completed_at": datetime.datetime.utcfromtimestamp(completed_at).isoformat() + "Z",
        "total_latency_ms": round(end_to_end_ms, 1),
        "k8s_api_latency_ms": round(k8s_call_ms, 1),
        "within_sla": end_to_end_ms < 15_000,
        "target_deployment": f"{REMEDIATION_NAMESPACE}/{REMEDIATION_TARGET_DEPLOYMENT}",
        "rca_confidence_pct": round(confidence * 100, 2),
        "trigger_log_snippet": log_text[:250],
        "success": success,
    }

    with state_lock:
        system_state["remediations"].appendleft(record)
        system_state["last_remediation_at"] = completed_at
        system_state["status"] = "remediating"


# ─────────────────────────────────────────────────────────────────────────────
# Prometheus Background Poller (every 2 seconds)
# ─────────────────────────────────────────────────────────────────────────────
def _prom_query(query: str) -> Optional[float]:
    try:
        resp = requests.get(
            f"{PROMETHEUS_URL}/api/v1/query",
            params={"query": query},
            timeout=2.0,
        )
        data = resp.json()
        if data.get("status") == "success":
            results = data["data"]["result"]
            if results:
                return float(results[0]["value"][1])
    except Exception:
        pass
    return None


def prometheus_poller():
    logger.info("Prometheus poller started → %s", PROMETHEUS_URL)
    while True:
        # cAdvisor CPU rate for payment pods (cores → percent)
        cpu = _prom_query(
            'sum(rate(container_cpu_usage_seconds_total'
            '{namespace="default",pod=~"payment.*",container!=""}[30s])) * 100'
        )
        # HTTP 5xx error count
        err = _prom_query(
            'sum(increase(http_requests_total{status=~"5.."}[30s])) or vector(0)'
        )

        with state_lock:
            if cpu is not None:
                system_state["metrics"]["cpu_usage_percent"] = round(cpu, 2)
                system_state["metrics"]["prometheus_reachable"] = True
            if err is not None:
                system_state["metrics"]["error_rate"] = round(float(err), 2)
            system_state["metrics"]["last_prometheus_scrape"] = (
                datetime.datetime.utcnow().isoformat() + "Z"
            )
            if cpu is None and err is None:
                system_state["metrics"]["prometheus_reachable"] = False

        time.sleep(2)


# ─────────────────────────────────────────────────────────────────────────────
# Startup
# ─────────────────────────────────────────────────────────────────────────────
@app.on_event("startup")
async def startup():
    global ml_model
    logger.info("Training ML classifier on %d samples…", len(TRAINING_DATA))
    ml_model = train_model()
    with state_lock:
        system_state["model_ready"] = True

    t = threading.Thread(target=prometheus_poller, daemon=True, name="prom-poller")
    t.start()

    logger.info("🚀 AIOps Brain ready on http://0.0.0.0:8000")
    logger.info("   POST /logs       ← Fluent Bit ships logs here")
    logger.info("   GET  /status     ← Dashboard polls here")
    logger.info("   POST /simulate   ← Manual trigger for demo")


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────
def _extract_log_strings(payload: Any) -> List[str]:
    """
    Fluent Bit HTTP output sends records in several possible shapes.
    Normalise them all to a flat list of plain log strings.
    """
    entries: List[str] = []

    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict):
                # Fluent Bit msgpack/json: {"log": "...", "kubernetes": {...}}
                text = item.get("log") or item.get("message") or json.dumps(item)
                entries.append(str(text))
            elif isinstance(item, str):
                entries.append(item)
    elif isinstance(payload, dict):
        text = payload.get("log") or payload.get("message") or json.dumps(payload)
        entries.append(str(text))
    else:
        entries.append(str(payload))

    return [e.strip() for e in entries if e.strip()]


def _classify_and_maybe_remediate(log_text: str, received_at: float) -> Dict:
    """Run ML inference and trigger remediation if conditions are met."""
    proba = ml_model.predict_proba([log_text])[0]
    predicted_class = int(np.argmax(proba))
    confidence = float(proba[predicted_class])
    label = "Critical" if predicted_class == 1 else "Normal"

    anomaly = {
        "received_at": datetime.datetime.utcfromtimestamp(received_at).isoformat() + "Z",
        "log": log_text[:300],
        "label": label,
        "confidence_pct": round(confidence * 100, 2),
        "triggered_remediation": False,
    }

    with state_lock:
        system_state["logs_received"] += 1
        if predicted_class == 1:
            system_state["logs_classified_critical"] += 1

    if predicted_class == 1 and confidence >= CRITICAL_CONFIDENCE_THRESHOLD:
        logger.warning(
            "🔴 CRITICAL [%.1f%%]: %s", confidence * 100, log_text[:100]
        )

        with state_lock:
            last_rem = system_state["last_remediation_at"]
            cpu_pct = system_state["metrics"]["cpu_usage_percent"]
            prom_reachable = system_state["metrics"]["prometheus_reachable"]

        cooldown_ok = (
            last_rem is None or (time.time() - last_rem) > REMEDIATION_COOLDOWN_SECS
        )
        # RCA decision:
        #   Primary gate  — ML confidence ≥ threshold (already satisfied here)
        #   Secondary gate — Prometheus shows CPU spike OR Prometheus unreachable
        #                    (if Prometheus is down we trust the ML model alone)
        prom_gate = (not prom_reachable) or (cpu_pct > 30.0)

        if cooldown_ok and prom_gate:
            anomaly["triggered_remediation"] = True
            t = threading.Thread(
                target=handle_critical_alert,
                args=(log_text, confidence, received_at),
                daemon=True,
                name="remediator",
            )
            t.start()

        with state_lock:
            system_state["status"] = "critical"

    else:
        logger.info("🟢 Normal [%.1f%%]: %s", confidence * 100, log_text[:80])
        with state_lock:
            if system_state["status"] not in ("critical", "remediating"):
                system_state["status"] = "healthy"

    with state_lock:
        system_state["anomalies"].appendleft(anomaly)

    return anomaly


# ─────────────────────────────────────────────────────────────────────────────
# Endpoints
# ─────────────────────────────────────────────────────────────────────────────
@app.post("/logs")
async def ingest_logs(request: Request):
    """
    Receives filtered error logs from Fluent Bit.
    Runs ML classification and triggers remediation when warranted.
    """
    received_at = time.time()

    raw = await request.body()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON body")

    if ml_model is None:
        raise HTTPException(status_code=503, detail="ML model not ready yet")

    log_strings = _extract_log_strings(payload)
    results = [_classify_and_maybe_remediate(ls, received_at) for ls in log_strings]

    return {"processed": len(results), "results": results}


@app.get("/status")
def get_status():
    """Polled by the dashboard every second."""
    with state_lock:
        return {
            "status": system_state["status"],
            "model_ready": system_state["model_ready"],
            "metrics": {**system_state["metrics"]},
            "anomalies": list(system_state["anomalies"])[:20],
            "remediations": list(system_state["remediations"])[:10],
            "counters": {
                "logs_received": system_state["logs_received"],
                "logs_classified_critical": system_state["logs_classified_critical"],
            },
            "last_updated": datetime.datetime.utcnow().isoformat() + "Z",
        }


@app.post("/simulate")
async def simulate(
    log_text: str = "ERROR: Database Timeout Exception Connection pool exhausted OOM",
):
    """
    Manually inject a critical log string to test the full RCA → remediation
    pipeline without needing Fluent Bit running.

    Usage: curl -X POST "http://localhost:8000/simulate?log_text=ERROR+OOM+crash"
    """
    if ml_model is None:
        raise HTTPException(status_code=503, detail="ML model not ready yet")

    received_at = time.time()
    result = _classify_and_maybe_remediate(log_text, received_at)
    return {"simulated": True, "result": result}


@app.get("/health")
def health():
    return {
        "status": "ok",
        "model_ready": system_state["model_ready"],
        "uptime_s": round(time.time(), 0),
    }


# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        log_level="info",
        reload=False,
    )

# Chaos Engineering & Resilience Platform for Kubernetes

Hackathon project: ingest live logs from a k3d cluster, run ML-based root cause analysis, and trigger automated remediation — end to end under 15 seconds.

---

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│                    k3d Cluster (chaos-cluster)           │
│                                                         │
│  ┌──────────┐   ┌──────────┐   ┌──────────────────┐   │
│  │ frontend │   │   cart   │   │     payment      │   │
│  │ nginx    │   │ nginx    │   │ python:alpine    │   │
│  │ :80      │   │ :80      │   │ GET /trigger-fail│   │
│  └──────────┘   └──────────┘   └──────────────────┘   │
│                                        │                │
│                               logs to stdout            │
│                                        │                │
│  ┌──────────────────────────────────────▼────────────┐  │
│  │              Fluent Bit DaemonSet                 │  │
│  │  tail /var/log/containers/*.log                   │  │
│  │  grep filter: ERROR|Exception|Fail|CRITICAL only  │  │
│  │  HTTP POST → host.k3d.internal:8000/logs          │  │
│  └───────────────────────────────────────────────────┘  │
│                                                         │
│  ┌───────────────────────────────────────────────────┐  │
│  │              Prometheus                           │  │
│  │  scrape_interval: 1s                              │  │
│  │  cAdvisor + pod metrics                           │  │
│  └───────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────┘
              │ (host.k3d.internal)          │ (port-forward)
              ▼                              ▼
┌─────────────────────────┐      ┌──────────────────┐
│   AI Backend (FastAPI)  │      │   Prometheus UI  │
│   localhost:8000        │      │   localhost:9090 │
│                         │      └──────────────────┘
│  POST /logs             │
│  ├─ TF-IDF + LogReg ML  │
│  ├─ Prometheus poller   │
│  ├─ RCA logic           │
│  └─ k8s rollout restart │
│                         │
│  GET /status            │
│  POST /simulate         │
└────────────┬────────────┘
             │ polls /status every 1s
             ▼
┌─────────────────────────┐
│  Next.js Dashboard      │
│  localhost:3000         │
│                         │
│  ┌─────────────────┐    │
│  │ Status Banner   │    │
│  │ CPU Area Chart  │    │
│  │ Anomaly Feed    │    │
│  │ Remediation     │    │
│  │ Alert (flashes) │    │
│  └─────────────────┘    │
└─────────────────────────┘
```

---

## Folder Structure

```
hps3/
├── ai-env/                        # Python virtual environment
├── ai-backend/
│   ├── main.py                    # FastAPI app — ML model, RCA, k8s remediation
│   └── requirements.txt
├── frontend-dashboard/
│   ├── pages/
│   │   ├── _app.js
│   │   └── index.js               # Main dashboard page
│   ├── styles/
│   │   └── globals.css
│   ├── package.json
│   ├── next.config.js
│   ├── tailwind.config.js
│   └── postcss.config.js
└── k3d-manifests/
    ├── 00-namespaces.yaml          # default + monitoring namespaces
    ├── 01-apps.yaml                # frontend, cart, payment deployments
    ├── 02-prometheus.yaml          # Prometheus + RBAC
    └── 03-fluent-bit.yaml          # Fluent Bit DaemonSet + RBAC
```

---

## Prerequisites

- Docker Desktop (WSL2 backend enabled)
- k3d installed: `curl -s https://raw.githubusercontent.com/k3d-io/k3d/main/install.sh | bash`
- kubectl installed: `sudo curl -LO ... && sudo install kubectl /usr/local/bin/kubectl`
- Node 20 via nvm: `nvm install 20`
- Python 3.12 venv with packages (see below)

---

## Setup Commands (run once)

### 1. Create k3d cluster
```bash
k3d cluster create chaos-cluster -p "8080:80@loadbalancer"
kubectl get nodes
```

### 2. Create Python venv and install packages
```bash
cd ~/hps3
python3 -m venv ai-env
source ai-env/bin/activate
pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cpu
pip install transformers scikit-learn fastapi uvicorn kubernetes requests
```

### 3. Fix file permissions (needed once after initial file creation)
```bash
sudo chown -R aditi:aditi ~/hps3
```

---

## Running the System (5 terminals)

### Terminal 1 — Deploy to cluster
```bash
cd ~/hps3
kubectl apply -f k3d-manifests/00-namespaces.yaml
kubectl apply -f k3d-manifests/01-apps.yaml
kubectl apply -f k3d-manifests/02-prometheus.yaml
kubectl apply -f k3d-manifests/03-fluent-bit.yaml
kubectl get pods -A
```

### Terminal 2 — Prometheus port-forward (keep running)
```bash
kubectl port-forward -n monitoring svc/prometheus 9090:9090
```

### Terminal 3 — AI Backend (keep running)
```bash
cd ~/hps3
source ai-env/bin/activate
PROMETHEUS_URL=http://localhost:9090 python3 ai-backend/main.py
```

Expected startup output:
```
Training ML classifier on 80 samples…
ML model trained — 80 samples (40 normal, 40 critical)
🚀 AIOps Brain ready on http://0.0.0.0:8000
```

### Terminal 4 — Frontend dashboard (keep running)
```bash
cd ~/hps3/frontend-dashboard
npm install
npm run dev
# Opens at http://localhost:3000
```

### Terminal 5 — Payment port-forward (keep running)
```bash
kubectl port-forward -n default svc/payment 8081:8080
```

---

## Triggering the Demo

### Option A — Full pipeline (Fluent Bit → FastAPI → Remediation)
```bash
curl http://localhost:8081/trigger-fail
```
This causes the payment pod to log 30 massive ERROR JSON payloads + 8 second CPU spike.
Fluent Bit picks them up, filters for ERROR, and POSTs to the FastAPI.

### Option B — Direct AI test (bypasses Fluent Bit, good for quick demo)
```bash
curl -X POST "http://localhost:8000/simulate?log_text=ERROR+Database+Timeout+OOM+Connection+pool+exhausted"
```

---

## What Happens During the Demo

1. Payment pod logs `CRITICAL FAILURE: Database Timeout Exception OOM...` (30 times)
2. Fluent Bit grep filter catches lines matching `ERROR|Exception|Fail|CRITICAL|FATAL`
3. Fluent Bit HTTP-POSTs filtered logs to `http://host.k3d.internal:8000/logs`
4. FastAPI classifies each log with TF-IDF + LogisticRegression ML model
5. Confidence ≥ 75% → RCA confirms critical anomaly
6. Kubernetes Python client patches `deployment/payment` with restart annotation
7. Terminal 3 prints: `⏱️ LATENCY PROOF: xxx ms — ✅ WITHIN SLA`
8. Dashboard flashes orange **REMEDIATION TRIGGERED** alert with RCA confidence %

---

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/logs` | Receives filtered logs from Fluent Bit |
| GET | `/status` | Polled by dashboard every 1s |
| POST | `/simulate` | Inject a test log string manually |
| GET | `/health` | Liveness check |
| GET | `/docs` | Swagger UI |

---

## ML Model Details

- **Algorithm**: TF-IDF vectorizer (2000 features, 1–3 ngrams) + Logistic Regression
- **Training data**: 80 hardcoded log samples (40 normal, 40 critical)
- **Why not HuggingFace/Transformers**: CPU-only constraint, model trains in <1s
- **Inference time**: ~1ms per log string
- **Confidence threshold**: 75% to trigger RCA

---

## RCA Decision Logic

```
incoming log
    │
    ▼
ML model predicts "Critical" with confidence ≥ 75%?
    │ YES
    ▼
Cooldown OK (no remediation in last 60s)?
    │ YES
    ▼
Prometheus shows CPU spike OR Prometheus unreachable?
    │ YES
    ▼
trigger_rollout_restart(deployment/payment, namespace/default)
    │
    ▼
Log end-to-end latency → must be < 15,000 ms
```

---

## CPU Optimization Tricks

| Technique | Saving |
|-----------|--------|
| Fluent Bit grep filter runs BEFORE Kubernetes metadata enrichment | ~99% of logs dropped early |
| Fluent Bit `Mem_Buf_Limit 5MB` | Caps memory per input |
| Prometheus `storage.tsdb.retention.time=1h` | Minimal disk usage |
| TF-IDF + LogReg instead of Transformers | ~200x faster inference on CPU |
| `sublinear_tf=True` in TF-IDF | Reduces repeated-term dominance |
| Resource limits on all pods | Prevents runaway memory/CPU |

---

## Known Issues & Fixes

### Payment pod CrashLoopBackOff
The ConfigMap-mounted Python script may fail due to CRLF line endings when files are created via the Windows/WSL bridge.

**Fix**: Delete and recreate the ConfigMap after converting line endings:
```bash
sed -i 's/\r//' k3d-manifests/01-apps.yaml
kubectl delete configmap payment-server-script -n default
kubectl apply -f k3d-manifests/01-apps.yaml
kubectl rollout restart deployment/payment -n default
```

### npm EACCES permission error
Files created via WSL UNC path have Windows ownership.

**Fix**:
```bash
sudo chown -R aditi:aditi ~/hps3
```

### port-forward "stuck" terminal
This is expected — `kubectl port-forward` is a long-running blocking command. Leave it running and use a separate terminal.

---

## Environment

- OS: Windows 11 + WSL2 (Ubuntu)
- Cluster: k3d (k3s in Docker) — single node `chaos-cluster`
- Python: 3.12 in venv
- Node: 20 (via nvm)
- No GPU — all ML runs on CPU

# ☁️ Cloud Database Reliability Platform

A production-grade platform for **automated database monitoring, backup verification, health checks, slow query detection, performance reporting, and alerting** — built on AWS RDS, Lambda, CloudWatch, and S3.

---

## 🧱 Architecture Overview

```
┌─────────────────────────────────────────────────────────────┐
│                   Cloud DB Reliability Platform              │
│                                                             │
│  ┌──────────┐   ┌──────────┐   ┌──────────┐   ┌────────┐  │
│  │  AWS RDS │   │  Lambda  │   │CloudWatch│   │  S3    │  │
│  │ (MySQL/  │──▶│ Functions│──▶│ Metrics  │──▶│Reports │  │
│  │ Postgres)│   │          │   │ & Alarms │   │& Logs  │  │
│  └──────────┘   └──────────┘   └──────────┘   └────────┘  │
│        │               │                                    │
│        ▼               ▼                                    │
│  ┌──────────┐   ┌──────────┐                               │
│  │  Health  │   │  Alerting│                               │
│  │  Checks  │   │  System  │                               │
│  └──────────┘   └──────────┘                               │
└─────────────────────────────────────────────────────────────┘
```

---

## 🚀 Features

| Feature | Description |
|--------|-------------|
| ✅ **Backup Verification** | Automatically restores and validates RDS snapshots |
| 🏥 **Health Checks** | Monitors CPU, memory, connections, storage, and replication lag |
| 🐢 **Slow Query Detection** | Parses RDS slow query logs and flags queries above threshold |
| 📊 **Performance Reporting** | Generates HTML/JSON reports uploaded to S3 |
| 🚨 **Alerting System** | CloudWatch alarms + SNS notifications via email/Slack |

---

## 📁 Project Structure

```
cloud-db-reliability-platform/
├── src/
│   ├── backup/          # Backup verification logic
│   ├── health/          # Health check modules
│   ├── queries/         # Slow query detection
│   ├── reporting/       # Performance report generation
│   ├── alerting/        # Alert management
│   └── utils/           # Shared utilities (AWS clients, logger)
├── lambda/              # AWS Lambda function handlers
├── sql/                 # SQL scripts for analysis
├── config/              # Configuration files
├── tests/               # Unit and integration tests
├── docs/                # Architecture and setup docs
├── requirements.txt
├── template.yaml        # AWS SAM template
└── README.md
```

---

## ⚙️ Setup & Installation

### Prerequisites
- Python 3.11+
- AWS CLI configured (`aws configure`)
- AWS SAM CLI (`pip install aws-sam-cli`)
- An RDS instance (MySQL or PostgreSQL)

### 1. Clone & Install

```bash
git clone https://github.com/your-username/cloud-db-reliability-platform.git
cd cloud-db-reliability-platform
pip install -r requirements.txt
```

### 2. Configure Environment

```bash
cp config/config.example.yaml config/config.yaml
# Edit config/config.yaml with your RDS, S3, SNS settings
```

### 3. Set Environment Variables

```bash
export DB_HOST=your-rds-endpoint.amazonaws.com
export DB_PORT=5432
export DB_NAME=your_database
export DB_USER=your_username
export DB_PASSWORD=your_password
export S3_BUCKET=your-reports-bucket
export SNS_TOPIC_ARN=arn:aws:sns:us-east-1:123456789:db-alerts
export SLOW_QUERY_THRESHOLD=2.0  # seconds
```

### 4. Deploy Lambda Functions

```bash
sam build
sam deploy --guided
```

---

## 🔁 Lambda Function Schedule

| Function | Schedule | Purpose |
|----------|----------|---------|
| `health-check` | Every 5 min | DB health metrics |
| `backup-verifier` | Daily 02:00 UTC | Verify latest snapshot |
| `slow-query-detector` | Every 15 min | Parse & flag slow queries |
| `performance-reporter` | Weekly Sunday | Generate full report |
| `alert-manager` | Event-driven | CloudWatch alarm handler |

---

## 📊 Sample Report Output

Performance reports are stored in S3 as `reports/YYYY-MM-DD/performance_report.html` and include:
- CPU / Memory / Storage utilization charts
- Active connections over time
- Top 10 slowest queries
- Replication lag history
- Backup verification status

---

## 🧪 Running Tests

```bash
pytest tests/ -v --cov=src --cov-report=term-missing
```

---

## 📌 Technologies Used

- **AWS RDS** — Managed relational database
- **AWS Lambda** — Serverless compute for automation
- **AWS CloudWatch** — Metrics, logs, and alarms
- **AWS S3** — Report storage and backup artifacts
- **AWS SNS** — Alerting and notifications
- **Python 3.11** — Core application logic
- **Boto3** — AWS SDK for Python
- **SQLAlchemy** — Database ORM
- **Jinja2** — HTML report templating

---

## 🤝 Contributing

Pull requests are welcome. Please open an issue first to discuss changes.

---

## 📄 License

MIT License — see [LICENSE](LICENSE) for details.

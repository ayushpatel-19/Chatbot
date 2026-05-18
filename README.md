# 🧠 Universal AI Intelligence Engine

A **100% local, LLM-powered data intelligence system** that can:
- Accept ANY data format (CSV, Excel, PDF, JSON, Word, etc.)
- Automatically understand data structure using AI
- Answer natural language questions
- Calculate advanced analytics automatically
- Monitor data changes in real-time
- Generate proactive alerts
- Retrieve specific records by name, ID, location, etc.

**Everything runs locally. Zero cloud costs. Complete privacy.**

---

## 🚀 Features

### 🔍 **Universal Data Ingestion**
- Drop any file → AI understands it automatically
- Supported: CSV, TSV, Excel, JSON, PDF, Word, Text
- No manual schema configuration needed

### 💬 **Natural Language Queries**
- "What's our total revenue?"
- "Show me customer John Doe's orders"
- "Any anomalies detected?"
- "Compare Q1 vs Q2 sales"

### 📊 **Auto-Analytics Engine**
Automatically calculates:
- Revenue, Profit Margins, ROI
- Customer Lifetime Value (CLV)
- Retention/Churn Rates
- Moving Averages, Trends
- Correlations, Forecasts
- And 20+ more metrics

### ⚡ **Real-Time Monitoring**
- Live data tracking
- Change detection
- Anomaly alerts
- Proactive notifications

### 🎯 **Precision Retrieval**
- Find records by name, ID, location
- Fuzzy matching
- Multi-criteria search

### 🔒 **100% Local & Private**
- No cloud APIs
- No data leaves your machine
- Fully offline capable

---

## 📋 Prerequisites

### System Requirements
- **OS:** Linux, macOS, or Windows (WSL2)
- **RAM:** 8GB minimum (16GB recommended)
- **Storage:** 20GB free space
- **CPU:** Modern multi-core processor
- **GPU:** Optional (speeds up LLM inference)

### Required Software
1. **Python 3.10+**
2. **Node.js 18+**
3. **PostgreSQL 14+**
4. **Redis** (latest)
5. **Ollama** (for local LLM)

---

## 🛠️ Installation Guide

### Step 1: Install Ollama & Download Models
```bash
# Install Ollama (Linux/macOS)
curl -fsSL https://ollama.ai/install.sh | sh

# For Windows: Download from https://ollama.ai/download

# Download Llama 3 model (8GB)
ollama pull qwen2.5:7b

# Verify installation
ollama run qwen2.5:7b "Hello, test!"
# Press Ctrl+D to exit
```

### Step 2: Install PostgreSQL
```bash
# Ubuntu/Debian
sudo apt update
sudo apt install postgresql postgresql-contrib

# macOS
brew install postgresql@14
brew services start postgresql@14

# Create database
sudo -u postgres psql
postgres=# CREATE DATABASE ai_engine;
postgres=# CREATE USER aiengine WITH PASSWORD 'your_secure_password';
postgres=# GRANT ALL PRIVILEGES ON DATABASE ai_engine TO aiengine;
postgres=# \q
```

### Step 3: Install Redis
```bash
# Ubuntu/Debian
sudo apt install redis-server
sudo systemctl start redis

# macOS
brew install redis
brew services start redis

# Verify
redis-cli ping
# Should return: PONG
```

### Step 4: Clone & Setup Backend
```bash
# Clone repository (or create project folder)
mkdir universal-ai-engine
cd universal-ai-engine

# Create backend structure
mkdir -p backend/app/{models,services,routers,utils}

# Copy all backend code files to appropriate locations
# (from previous parts)

# Create virtual environment
cd backend
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Download spaCy model for NER
python -m spacy download en_core_web_sm
```

### Step 5: Configure Environment
```bash
# Create .env file in backend/
cd backend
cp .env.example .env

# Edit .env file
nano .env
```

**Edit `.env`:**
```env
# Database
DATABASE_URL=postgresql://aiengine:your_secure_password@localhost:5432/ai_engine

# Redis
REDIS_URL=redis://localhost:6379

# Ollama
OLLAMA_HOST=http://localhost:11434
OLLAMA_MODEL=qwen2.5:7b

# ChromaDB
CHROMA_PERSIST_DIR=./chroma_db

# Embeddings
EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2

# File Upload
UPLOAD_DIR=./uploads
MAX_FILE_SIZE=104857600

# Security
SECRET_KEY=your-very-secure-random-key-here-change-this
ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=30

# Monitoring
MONITORING_INTERVAL=5

# Alerts
ALERT_THRESHOLD_CRITICAL=0.9
ALERT_THRESHOLD_HIGH=0.7
ALERT_THRESHOLD_MEDIUM=0.5
```

### Step 6: Initialize Database
```bash
# Still in backend/ directory
python -c "from app.models.database import init_db; init_db()"
```

### Step 7: Setup Frontend
```bash
# Go back to project root
cd ..

# Setup frontend
cd frontend

# Install dependencies
npm install

# Create .env file for frontend
echo "VITE_API_URL=http://localhost:8000" > .env
echo "VITE_WS_URL=ws://localhost:8000" >> .env
```

---

## 🚀 Running the Application

### Windows / Docker Quick Start
```bat
start.bat
```

Docker publishes the app at:
- App: http://localhost:18080
- HTTPS: https://localhost:10443
- Grafana: http://localhost:3001
- Prometheus: http://localhost:9090

Login:
- username: `ayush`
- password: `ayush1234`

The manual frontend dev server below uses http://localhost:3000, but the Docker/start.bat setup uses http://localhost:18080.

### Terminal 1: Start Ollama (if not running as service)
```bash
ollama serve
```

### Terminal 2: Start Backend
```bash
cd backend
source venv/bin/activate  # Windows: venv\Scripts\activate
python -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

**Backend will be available at:** http://localhost:8000

### Terminal 3: Start Frontend
```bash
cd frontend
npm run dev
```

**Frontend will be available at:** http://localhost:3000

---

## 📖 Usage Guide

### 1. Upload Data

1. Open http://localhost:18080 when using Docker/start.bat, or http://localhost:3000 when using the manual dev server
2. Go to "Data Ingestion" tab
3. Drag & drop any data file
4. Wait for "Ingestion Complete" ✅
5. Real-time monitoring starts automatically

### 2. Ask Questions

1. Go to "Ask Questions" tab
2. Type natural language queries:
   - "What's the total revenue?"
   - "Show me all customers in New York"
   - "Find order #12345"
   - "Any anomalies this week?"

### 3. View Analytics

- Dashboard shows key metrics automatically
- Metrics calculated based on available data
- Updates in real-time

### 4. Monitor Alerts

- Alert Center shows proactive notifications
- Critical issues popup automatically
- Acknowledge alerts when resolved

---

## 🔧 Configuration

### Change LLM Model
```bash
# Download alternative model
ollama pull qwen2.5:7b

# Update .env
OLLAMA_MODEL=qwen2.5:7b

# Restart backend
```

### Adjust Monitoring Interval

Edit `backend/.env`:
```env
MONITORING_INTERVAL=10  # Check every 10 seconds
```

### Enable/Disable Features

All configuration in `backend/app/config.py`

---

## 🐛 Troubleshooting

### Ollama Not Responding
```bash
# Check if Ollama is running
ollama list

# Restart Ollama
pkill ollama
ollama serve
```

### Database Connection Error
```bash
# Check PostgreSQL status
sudo systemctl status postgresql

# Restart PostgreSQL
sudo systemctl restart postgresql

# Verify connection
psql -U aiengine -d ai_engine -h localhost
```

### Port Already in Use
```bash
# Backend (8000)
lsof -ti:8000 | xargs kill -9

# Frontend (3000)
lsof -ti:3000 | xargs kill -9
```

### ChromaDB Errors
```bash
# Delete and recreate
rm -rf backend/chroma_db
# Re-ingest data
```

### "Module not found" Errors
```bash
# Reinstall dependencies
cd backend
pip install -r requirements.txt --force-reinstall

cd ../frontend
rm -rf node_modules package-lock.json
npm install
```

---

## 📁 Project Structure
```
universal-ai-engine/
├── backend/
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py
│   │   ├── config.py
│   │   ├── models/
│   │   │   ├── database.py
│   │   │   └── schemas.py
│   │   ├── services/
│   │   │   ├── llm_service.py
│   │   │   ├── vector_service.py
│   │   │   ├── ingestion_service.py
│   │   │   ├── query_service.py
│   │   │   ├── analytics_service.py
│   │   │   ├── monitoring_service.py
│   │   │   ├── alert_service.py
│   │   │   ├── retrieval_service.py
│   │   │   └── schema_understanding_service.py
│   │   ├── routers/
│   │   │   ├── ingestion.py
│   │   │   ├── query.py
│   │   │   ├── analytics.py
│   │   │   ├── alerts.py
│   │   │   └── sources.py
│   │   └── utils/
│   │       ├── embeddings.py
│   │       ├── file_parsers.py
│   │       └── ner.py
│   ├── requirements.txt
│   ├── .env
│   └── .env.example
├── frontend/
│   ├── public/
│   │   └── index.html
│   ├── src/
│   │   ├── components/
│   │   │   ├── AlertCenter.jsx
│   │   │   ├── ChatInterface.jsx
│   │   │   ├── Dashboard.jsx
│   │   │   ├── DataExplorer.jsx
│   │   │   ├── DataIngestion.jsx
│   │   │   └── Settings.jsx
│   │   ├── services/
│   │   │   ├── api.js
│   │   │   └── websocket.js
│   │   ├── styles/
│   │   │   └── App.css
│   │   ├── App.jsx
│   │   └── main.jsx
│   ├── package.json
│   ├── vite.config.js
│   └── .env
└── README.md
```

---

## 🎯 Next Steps

### Enhance the System

1. **Add more data sources:**
   - Database connections (MySQL, MongoDB)
   - API integrations
   - Real-time streams

2. **Improve LLM:**
   - Try different models (Mistral, CodeLlama)
   - Fine-tune on your domain

3. **Advanced Analytics:**
   - Custom metric definitions
   - Machine learning predictions
   - Automated reports

4. **Enterprise Features:**
   - User authentication
   - Role-based access
   - Multi-tenancy

---

## 🆘 Support

### Common Questions

**Q: Can I use GPT-4 instead of Llama3?**
A: This system is designed for local LLMs. For cloud APIs, you'd need to modify the LLM service.

**Q: How much data can it handle?**
A: Tested with millions of records. Performance depends on your hardware.

**Q: Is my data secure?**
A: Yes! Everything runs locally. No data ever leaves your machine.

**Q: Can I deploy this to production?**
A: Yes, but add authentication, HTTPS, and proper security measures first.

---

## 📄 License

MIT License - Use freely, modify as needed.

---

## 🙏 Acknowledgments

Built with:
- Ollama (Local LLM runtime)
- FastAPI (Backend framework)
- React (Frontend framework)
- ChromaDB (Vector database)
- PostgreSQL (Data storage)
- And many amazing open-source libraries!

---

## 🎉 You're All Set!

Your Universal AI Intelligence Engine is ready to use!

**Start analyzing your data with the power of AI - 100% locally, 100% free!**
```bash
# Quick start
cd backend && source venv/bin/activate && uvicorn app.main:app --reload &
cd ../frontend && npm run dev
```

**Open:** http://localhost:3000

**Upload data → Ask questions → Get insights! 🚀**

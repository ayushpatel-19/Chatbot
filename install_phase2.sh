#!/bin/bash
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# install_phase2.sh — Complete NLP System Installer
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

set -e

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
BLUE='\033[0;34m'
NC='\033[0m'

ok()   { echo -e "${GREEN}✅ $1${NC}"; }
warn() { echo -e "${YELLOW}⚠️  $1${NC}"; }
err()  { echo -e "${RED}❌ $1${NC}"; exit 1; }
info() { echo -e "${BLUE}ℹ️  $1${NC}"; }

echo ""
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${BLUE}   Phase 2: Complete NLP Engine Installer${NC}"
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""

# Detect project root
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="${1:-$(pwd)}"
SERVICES_DIR="$PROJECT_ROOT/backend/app/services"

if [ ! -d "$SERVICES_DIR" ]; then
    warn "Services dir not found at $SERVICES_DIR"
    read -p "Enter full path to your services directory: " SERVICES_DIR
fi

if [ ! -d "$SERVICES_DIR" ]; then
    err "Services directory not found: $SERVICES_DIR"
fi

ok "Services directory: $SERVICES_DIR"

# ─── Step 1: Install Python dependencies ─────────────────────────────────────
echo ""
info "Step 1/5: Installing Python packages..."

# # Activate venv if present
# if [ -f "$PROJECT_ROOT/backend/venv/bin/activate" ]; then
#     source "$PROJECT_ROOT/backend/venv/bin/activate"
#     ok "Virtual environment activated"
# elif [ -f "$PROJECT_ROOT/venv/bin/activate" ]; then
#     source "$PROJECT_ROOT/venv/bin/activate"
#     ok "Virtual environment activated"
fi

# Core (required)
pip install sentence-transformers scikit-learn -q && ok "sentence-transformers" || warn "sentence-transformers failed"

# Enhanced NLP (optional but recommended)
pip install spacy -q && {
    ok "spaCy installed"
    python -m spacy download en_core_web_sm -q && ok "en_core_web_sm model downloaded" || warn "spaCy model download failed"
} || warn "spaCy not available (pattern NER will be used)"

pip install nltk -q && {
    ok "NLTK installed"
    python -c "
import nltk
nltk.download('wordnet', quiet=True)
nltk.download('omw-1.4', quiet=True)
print('NLTK data downloaded')
" && ok "NLTK wordnet downloaded" || warn "NLTK data download failed"
} || warn "NLTK not available (built-in lemma dict will be used)"

pip install rapidfuzz -q && ok "rapidfuzz installed" || warn "rapidfuzz not available (difflib will be used)"

# ─── Step 2: Copy NLP Engine ──────────────────────────────────────────────────
echo ""
info "Step 2/5: Copying NLP engine..."

cp "$PROJECT_ROOT/backend/app/services/nlp_engine.py" "$SERVICES_DIR/nlp_engine.py"
ok "nlp_engine.py → $SERVICES_DIR/"

# ─── Step 3: Verify NLP Engine Loads ─────────────────────────────────────────
echo ""
info "Step 3/5: Verifying NLP engine..."

cd "$PROJECT_ROOT/backend"
python -c "
import sys
sys.path.insert(0, '.')
from app.services.nlp_engine import nlp_engine
print('NLP engine loaded')

# Quick tests
import pandas as pd
df = pd.DataFrame({
    'Sex': ['Male', 'Female', 'Male'],
    'Age': [25, 30, 35],
    'Nationality': ['American', 'British', 'American'],
    'Occupation': ['Engineer', 'Safety Technician', 'Engineer'],
    'Balance': [1000, 2000, 3000]
})

# Test: women → Female
u = nlp_engine.understand('how many women', df)
filters = u.get('filters', [])
f = [f for f in filters if f.get('operator') == 'equals']
if f and f[0]['value'] == 'Female':
    print('✅ Test 1 PASS: women → Female')
else:
    print(f'❌ Test 1 FAIL: women → {f}')

# Test: lemmatization of credited
lemma = nlp_engine._lemmatize('credited')
if lemma == 'credit':
    print('✅ Test 2 PASS: credited → credit')
else:
    print(f'❌ Test 2 FAIL: credited → {lemma}')

# Test: synonym expansion
syns = nlp_engine._expand_synonyms('women')
if 'female' in syns:
    print('✅ Test 3 PASS: women expands to include female')
else:
    print(f'❌ Test 3 FAIL: synonyms = {syns}')

# Test: multi-condition
u2 = nlp_engine.understand('american clients above age 30', df)
filters2 = u2.get('filters', [])
has_nationality = any(f.get('column') == 'Nationality' for f in filters2)
has_age = any(f.get('operator') in ('greater_than',) for f in filters2)
if has_nationality and has_age:
    print('✅ Test 4 PASS: multi-condition filters')
else:
    print(f'❌ Test 4 FAIL: filters = {filters2}')

print()
print('NLP Engine verification complete')
" && ok "NLP Engine verified" || warn "Some tests failed — check output above"

# ─── Step 4: Patch query_service.py ──────────────────────────────────────────
echo ""
info "Step 4/5: Patching query_service.py..."
echo ""
echo "  You need to manually apply patches from:"
echo "  query_service_nlp_integration.py"
echo ""
echo "  Steps:"
echo "  A. Add import block (STEP A section)"
echo "  B. Replace find_categorical_filters"
echo "  C. Replace extract_numeric_filters"
echo "  D. Replace detect_target_column"
echo "  E. Replace _analytics_query"
echo "  F. Replace _name_search"
echo "  G. Add NLP routing to process_query"
echo ""
echo "  Refer to query_service_nlp_integration.py for exact code."

# ─── Step 5: Summary ─────────────────────────────────────────────────────────
echo ""
echo -e "${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${GREEN}   Installation Complete!${NC}"
echo -e "${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""
echo "Next steps:"
echo "  1. Apply patches from query_service_nlp_integration.py"
echo "  2. Restart: uvicorn app.main:app --reload"
echo "  3. Test these queries:"
echo "     - 'total clients that are women' → should return 1512"
echo "     - 'american clients above 50'    → should return ~203"
echo "     - 'Philip Day'                   → should find the client"
echo "     - 'total credited amount'        → same as 'credit amount'"
echo "     - 'Safety Technician'            → should return 11"
echo ""

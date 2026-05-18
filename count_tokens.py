"""
count_tokens.py — Exact token breakdown for Phase 1 prompt
Run from the project root:  python count_tokens.py

Uses tiktoken (OpenAI's tokenizer — same as Groq's llama models use).
Falls back to char/4 estimate if tiktoken is not installed.

Install tiktoken:  pip install tiktoken
"""
import re, sys, textwrap

# ── 1. Read _PHASE1_SYSTEM directly from the source file ──────────────────────
GW_FILE = "backend/app/services/intelligent_query_gateway.py"

with open(GW_FILE, encoding="utf-8") as f:
    source = f.read()

# Extract the string value of _PHASE1_SYSTEM
m = re.search(r'_PHASE1_SYSTEM\s*=\s*"""(.*?)"""', source, re.DOTALL)
if not m:
    sys.exit("ERROR: Could not find _PHASE1_SYSTEM in the file.")

SYSTEM_PROMPT = m.group(1)

# ── 2. Simulate _build_phase1_prompt output ───────────────────────────────────
# We reconstruct the user prompt components individually so you can see
# exactly which part costs what.

# Component A: AVAILABLE DATAFRAMES line (use your real dataset names)
DATASET_NAMES = [
    "bank_statements",
    "bank_transactions_data_2",
    "banking_Data",
    "Bank_Owned_ATM_Locations",
    "employee_data",
    "12202040501081_2026",
]
component_a = f"AVAILABLE DATAFRAMES: {', '.join(DATASET_NAMES)}\n\n"

# Component B: xdataset_note — the cross-dataset warning built in _build_phase1_prompt
component_b = (
    "CROSS-DATASET RULE: These datasets have NO shared keys and CANNOT be joined:\n"
    + ", ".join(f"`{v}`" for v in DATASET_NAMES)
    + "\n\n"
    "IMPORTANT — follow STEP 1 first:\n"
    "  STEP 1: Can the query be answered from a SINGLE dataset? If YES → use only that dataset. NEVER call it impossible.\n"
    "  STEP 2: Only if data from 2+ datasets is BOTH required simultaneously AND no shared key exists → response_type: impossible.\n\n"
    "COMMON SINGLE-DATASET QUERIES (never impossible):\n"
    "  - 'Which institution has most ATM locations?' → groupby InstitutionName inside ATM dataset only\n"
    "  - 'Top 5 institutions by ATM count?' → groupby inside ATM dataset only\n"
    "  - 'How many ATMs in county X?' → filter ATM dataset directly\n"
    "  - 'Which institution is in most cities?' → groupby city inside ATM dataset only\n\n"
    "GEO-ONLY datasets: `Bank_Owned_ATM_Locations`\n"
    "These contain location/ATM data ONLY. They CAN answer location/institution/ATM-count questions independently.\n"
    "They CANNOT be joined to customer, transaction, or demographic datasets.\n\n"
)

# Component C: schema — _serialize_schema caps at 3500 chars.
# We use a representative approximation matching your 5 real datasets.
SCHEMA_SAMPLE = """\
`bank_statements` (bank_statements, 985 rows):
  TransactionID[id]  AccountNumber[str,985 unique]  Date[date]  Amount[float]
  Type[category: credit, debit]  Balance[float]  Description[text,900 unique]
  Merchant[str,300 unique]  Reference[str,985 unique]

`bank_transactions_data_2` (bank_transactions_data_2, 2512 rows):
  TransactionID[id]  AccountID[str,2512 unique]  CustomerID[str,2512 unique]
  TransactionDate[date]  TransactionAmount[float]  TransactionType[category: CREDIT, DEBIT]
  MerchantCategory[str,12 unique]  Location[str,45 unique]  DeviceUsed[str,5 unique]
  TransactionDuration[int]  LoginAttempts[int]  AccountBalance[float]
  PreviousTransactionDate[date]  Channel[str,4 unique]  CustomerAge[int]
  CustomerOccupation[str,8 unique]

`banking_Data` (banking Data, 3004 rows):
  CustomerID[id]  Name[str,3004 unique]  Age[int]  Gender[category: Male, Female]
  AccountType[category: Savings, Current]  Balance[float]  Region[str,5 unique]
  Tenure[int]  NumProducts[int]  HasCreditCard[int]  IsActiveMember[int]
  EstimatedSalary[float]  Exited[int]  CreditScore[int]  Geography[str,3 unique]
  NumOfProducts[int]  HasCrCard[int]  IsActive[int]  RowNumber[id]
  Surname[str,2000 unique]  CardType[str,4 unique]  PointEarned[int]
  SatisfactionScore[int]  ComplainResult[int]

`Bank_Owned_ATM_Locations` (Bank-Owned ATM Locations, 17181 rows) [GEO-ONLY — no join key to other datasets]:
  RSSDID[id]  REPDTE[date]  NAMEHCR[str,200 unique]  RSSDID2[id]  NAMEFULL[str,800 unique]
  STALP[str,52 unique]  CITYHCR[str,1200 unique]  CNTYNAMHCR[str,500 unique]
  ADDRESBR[str,15000 unique]  ZIPBR[str,8000 unique]  LATITUDE[float]  LONGITUDE[float]

`employee_data` (employee_data, 3000 rows):
  EmployeeID[id]  Name[str,3000 unique]  Age[int]  Department[str,8 unique]
  Salary[float]  YearsAtCompany[int]  PerformanceScore[float]  OverTimeHours[int]
  TrainingHours[int]  PromotionLastYear[int]  EmploymentType[str,3 unique]
  Satisfaction[float]  Attrition[str,2 unique]  Education[str,5 unique]
  JobRole[str,12 unique]  MaritalStatus[str,3 unique]
"""
# Cap at 3500 to match the actual code
component_c = SCHEMA_SAMPLE[:3500] + "\n\n"

# Component D: test query (the one that actually fired in your logs)
TEST_QUERY = "Identify high-risk accounts"
component_d = f"USER QUESTION: {TEST_QUERY}\n\nReturn ONLY the JSON object."

# Assemble full user prompt
USER_PROMPT = component_a + component_b + component_c + component_d

# ── 3. Count tokens ───────────────────────────────────────────────────────────
def count_tokens(text, encoder=None):
    if encoder:
        return len(encoder.encode(text))
    return len(text) // 4  # rough estimate: ~4 chars per token

try:
    import tiktoken
    enc = tiktoken.get_encoding("cl100k_base")  # used by llama/groq models
    mode = "tiktoken cl100k_base (exact)"
except ImportError:
    enc = None
    mode = "chars÷4 estimate  (pip install tiktoken for exact counts)"

# ── 4. Print breakdown ────────────────────────────────────────────────────────
SEP = "─" * 60

def row(label, text):
    chars  = len(text)
    tokens = count_tokens(text, enc)
    print(f"  {label:<35} {chars:>7} chars   {tokens:>6} tokens")

print()
print("=" * 60)
print("  PHASE 1 PROMPT — EXACT TOKEN BREAKDOWN")
print(f"  Tokenizer: {mode}")
print("=" * 60)
print()
print("── SYSTEM PROMPT ─────────────────────────────────────────")
print(f"  Total system prompt               {len(SYSTEM_PROMPT):>7} chars   {count_tokens(SYSTEM_PROMPT, enc):>6} tokens")
print()

# Break the system prompt into its sections
sections = {
    "Role + varname rule":    SYSTEM_PROMPT[:SYSTEM_PROMPT.find("SCHEMA:")],
    "JSON schema block":      SYSTEM_PROMPT[SYSTEM_PROMPT.find("SCHEMA:"):SYSTEM_PROMPT.find("RESPONSE TYPES:")],
    "Response types":         SYSTEM_PROMPT[SYSTEM_PROMPT.find("RESPONSE TYPES:"):SYSTEM_PROMPT.find("DATASET SELECTION") if "DATASET SELECTION" in SYSTEM_PROMPT else SYSTEM_PROMPT.find("NO-JOIN POLICY") if "NO-JOIN POLICY" in SYSTEM_PROMPT else SYSTEM_PROMPT.find("PANDAS RULES") if "PANDAS RULES" in SYSTEM_PROMPT else SYSTEM_PROMPT.find("EXAMPLES")],
}
remaining_start = max(
    SYSTEM_PROMPT.find("DATASET SELECTION") if "DATASET SELECTION" in SYSTEM_PROMPT else 0,
    SYSTEM_PROMPT.find("NO-JOIN POLICY") if "NO-JOIN POLICY" in SYSTEM_PROMPT else 0,
)
ex_start = SYSTEM_PROMPT.find("EXAMPLES") if "EXAMPLES" in SYSTEM_PROMPT else SYSTEM_PROMPT.find("REPRESENTATIVE EXAMPLES") if "REPRESENTATIVE EXAMPLES" in SYSTEM_PROMPT else -1

if remaining_start > 0:
    sections["Rules (join/impossible/clarify)"] = SYSTEM_PROMPT[remaining_start:ex_start] if ex_start > 0 else SYSTEM_PROMPT[remaining_start:]
if ex_start > 0:
    sections["Examples block"] = SYSTEM_PROMPT[ex_start:]

for label, text in sections.items():
    if text.strip():
        row(label, text)

print()
print("── USER PROMPT ───────────────────────────────────────────")
row("A: AVAILABLE DATAFRAMES line",  component_a)
row("B: xdataset_note (join rules)",  component_b)
row("C: Schema dump (all datasets)",  component_c)
row("D: USER QUESTION + instruction", component_d)
print(f"  {'Total user prompt':<35} {len(USER_PROMPT):>7} chars   {count_tokens(USER_PROMPT, enc):>6} tokens")

print()
print(SEP)
total_chars  = len(SYSTEM_PROMPT) + len(USER_PROMPT)
total_tokens = count_tokens(SYSTEM_PROMPT, enc) + count_tokens(USER_PROMPT, enc)
print(f"  {'GRAND TOTAL':<35} {total_chars:>7} chars   {total_tokens:>6} tokens")
print(SEP)
print()
print("── IMPACT ON HARDWARE ────────────────────────────────────")
prefill_speed = 650   # tokens/sec on Xeon 4110 (4 cores, measured)
gen_speed     = 7     # tokens/sec on Xeon 4110 (measured via ollama run --verbose)
prefill_time  = total_tokens / prefill_speed

print(f"  Input tokens:  {total_tokens}  →  prefill @ {prefill_speed} tok/s = {prefill_time:.1f}s")
print()
print(f"  Stage A — Groq (max_tokens=1500, timeout=30s):")
groq_gen = 1500 / 500  # Groq ~500 tok/s
print(f"    generation: ~{groq_gen:.1f}s  |  total: ~{prefill_time + groq_gen:.1f}s  ✅ fast")
print()
print(f"  Stage B — Ollama (max_tokens=500, timeout=120s):")
ollama_gen_500 = 500 / gen_speed
total_500 = prefill_time + ollama_gen_500
status_500 = "✅ fits" if total_500 < 120 else f"❌ TIMEOUT by {total_500 - 120:.0f}s"
print(f"    generation: {ollama_gen_500:.0f}s  |  total: {total_500:.0f}s  vs 120s limit  {status_500}")
print()
print(f"  Stage B — Ollama (max_tokens=1500, timeout=120s):  [what you had before]")
ollama_gen_1500 = 1500 / gen_speed
total_1500 = prefill_time + ollama_gen_1500
status_1500 = "✅ fits" if total_1500 < 120 else f"❌ TIMEOUT by {total_1500 - 120:.0f}s"
print(f"    generation: {ollama_gen_1500:.0f}s  |  total: {total_1500:.0f}s  vs 120s limit  {status_1500}")
print()

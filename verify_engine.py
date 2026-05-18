"""
verify_engine.py
================
Run this on your server to confirm the new engine is active.

Usage:
    python verify_engine.py

It checks:
1. pandas_code_engine.py is present
2. intelligent_query_gateway.py contains the new pipeline
3. The gateway singleton is the correct version
4. Clears the result cache (stale cached answers can serve old wrong results)
"""

import sys, os

# Add your backend to path — adjust if needed
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'backend'))

print("=" * 60)
print("ENGINE VERIFICATION")
print("=" * 60)

# ── Check 1: pandas_code_engine.py exists ────────────────────
pce_path = os.path.join(
    os.path.dirname(__file__),
    'backend/app/services/pandas_code_engine.py'
)
if os.path.exists(pce_path):
    size = os.path.getsize(pce_path)
    print(f"✅ pandas_code_engine.py found ({size:,} bytes)")
else:
    print(f"❌ pandas_code_engine.py NOT FOUND at: {pce_path}")
    print("   → Copy pandas_code_engine.py to backend/app/services/")
    sys.exit(1)

# ── Check 2: gateway contains new pipeline ───────────────────
gw_path = os.path.join(
    os.path.dirname(__file__),
    'backend/app/services/intelligent_query_gateway.py'
)
with open(gw_path) as f:
    gw_content = f.read()

if 'pandas_code_engine' in gw_content:
    print("✅ intelligent_query_gateway.py has pandas_code_engine")
else:
    print("❌ intelligent_query_gateway.py does NOT have pandas_code_engine")
    print("   → Replace intelligent_query_gateway.py with the new version")
    sys.exit(1)

if 'ai_query_engine' in gw_content and 'pandas_code_engine' in gw_content:
    # Check if ai_query_engine is still in the active pipeline
    lines = gw_content.split('\n')
    active_ai = [l for l in lines if 'ai_query_engine.query' in l and not l.strip().startswith('#')]
    if active_ai:
        print(f"⚠️  ai_query_engine is still ACTIVE in the pipeline ({len(active_ai)} call(s))")
        print("   → The old AI brain is still running alongside the new engine")
    else:
        print("✅ ai_query_engine removed from active pipeline")

# ── Check 3: result cache is clear ───────────────────────────
print("\nClearing result cache...")
try:
    os.environ.setdefault("DATABASE_URL", "sqlite:///./ai_engine.db")
    from app.services.intelligent_query_gateway import intelligent_query_gateway
    intelligent_query_gateway.invalidate_source_cache()
    print("✅ Cache cleared")
except Exception as e:
    print(f"⚠️  Could not clear cache automatically: {e}")
    print("   → Restart the server to clear cached results")

# ── Check 4: test the code engine directly ───────────────────
print("\nTesting pandas_code_engine directly...")
try:
    import pandas as pd
    from app.services.pandas_code_engine import PandasCodeEngine, _safe_varname, _is_safe_code

    engine = PandasCodeEngine()

    emp_df = pd.DataFrame({
        'EmployeeID': ['E001', 'E002', 'E003'],
        'Name': ['Alice Smith', 'Bob Jones', 'Carol White'],
        'JoiningDate': ['2020-03-15', '2023-12-01', '2019-07-22'],
    })

    sources = [{'name': 'employee_data', 'dataframe': emp_df}]
    code = "result = employee_data.sort_values('JoiningDate', ascending=False).iloc[0].to_dict()"
    res, err = engine._execute(code, sources)

    if err:
        print(f"❌ Engine execution failed: {err}")
    elif res.get('Name') == 'Bob Jones':
        print(f"✅ Engine executed correctly: last employee = {res['Name']} (joined {res['JoiningDate']})")
    else:
        print(f"⚠️  Unexpected result: {res}")
except Exception as e:
    print(f"❌ Engine test failed: {e}")

print("\n" + "=" * 60)
print("NEXT STEP: Restart your server")
print("  docker-compose restart   (if using Docker)")
print("  OR: kill uvicorn and restart it")
print("=" * 60)
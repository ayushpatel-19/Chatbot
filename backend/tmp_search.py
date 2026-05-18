import re
with open('app/services/intelligent_query_gateway.py', 'r', encoding='utf-8') as f:
    content = f.read()

lines = content.split('\n')

# Find _finalize and _phase2_result_package
for i, line in enumerate(lines):
    s = line.strip()
    if 'def _finalize' in s or 'def _phase2' in s or 'def _wrap' in s or 'def _package' in s:
        print(f"LINE {i+1}: {s[:130]}")

print()
# Find where DataFrame result gets wrapped into the response dict
for i, line in enumerate(lines):
    s = line.strip()
    if 'DataFrame' in s and ('type' in s or 'records' in s):
        print(f"LINE {i+1}: {s[:130]}")

import json
from pathlib import Path

import openpyxl

root = Path(r"D:\gui_agent_EXE\gui_agent")
wb = openpyxl.load_workbook(root / "browser用例清单.xlsx", data_only=True)
ws = wb.active
headers = [ws.cell(1, c).value for c in range(1, ws.max_column + 1)]
rows = []
for r in range(2, ws.max_row + 1):
    row = {}
    for c, header in enumerate(headers, 1):
        value = ws.cell(r, c).value
        row[header] = "" if value is None else str(value)
    if row.get("用例编号"):
        rows.append(row)
(root / "cases.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
print("wrote", len(rows))
for row in rows:
    print(row["用例编号"], row["用例名称"])

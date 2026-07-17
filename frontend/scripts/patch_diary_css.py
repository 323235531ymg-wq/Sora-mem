"""Add .diary-loading-hint CSS after .calendar-empty-text block."""
filepath = "src/App.css"

with open(filepath, "r", encoding="utf-8") as f:
    code = f.read()

old = """.calendar-entry-meta,
.calendar-empty-text {
  color: var(--text-faint) !important;
}"""

new = """.calendar-entry-meta,
.calendar-empty-text {
  color: var(--text-faint) !important;
}
.diary-loading-hint {
  text-align: center !important;
  font-size: 12px !important;
  color: var(--text-faint) !important;
  margin: 0 0 4px 0 !important;
  padding: 0 !important;
  letter-spacing: 0.02em !important;
}"""

if old in code:
    code = code.replace(old, new, 1)
    print("CSS patch: OK")
else:
    print("ERROR: pattern not found")
    exit(1)

with open(filepath, "w", encoding="utf-8") as f:
    f.write(code)

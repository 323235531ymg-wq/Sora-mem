"""Rollback: put CalendarPage back into conditional render chain, remove always-mounted div."""
filepath = "src/App.tsx"

with open(filepath, "r", encoding="utf-8") as f:
    code = f.read()

fixes = 0

# 1. Put CalendarPage back into the ternary chain
old_no_calendar = """          renderMomentsView()
        ) : activeView === 'memory' ? ("""
new_with_calendar = """          renderMomentsView()
        ) : activeView === 'calendar' ? (
          <CalendarPage initialMode={diaryToolMode} />
        ) : activeView === 'memory' ? ("""

if old_no_calendar in code:
    code = code.replace(old_no_calendar, new_with_calendar, 1)
    fixes += 1
    print("Fix 1 (restore calendar in ternary): OK")

# 2. Remove always-mounted div
old_always_mounted = """      <div style={{ display: activeView === 'calendar' ? undefined : 'none' }}>
          <CalendarPage initialMode={diaryToolMode} />
        </div>
      <div className={`mobile-bottom-fade"""
new_just_fade = """      <div className={`mobile-bottom-fade"""

if old_always_mounted in code:
    code = code.replace(old_always_mounted, new_just_fade, 1)
    fixes += 1
    print("Fix 2 (remove always-mounted div): OK")

with open(filepath, "w", encoding="utf-8") as f:
    f.write(code)

print(f"Done: {fixes} fixes")

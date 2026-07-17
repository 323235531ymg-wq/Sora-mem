"""Patch App.tsx:
1. Keep CalendarPage always mounted (CSS hide instead of unmount)
2. Move loading text to top of diary block as small centered gray text
"""

filepath = "src/App.tsx"

with open(filepath, "r", encoding="utf-8") as f:
    code = f.read()

fixes = 0

# --- Fix 1: Keep CalendarPage always mounted ---
# Remove from ternary chain
old_calendar_branch = """        ) : activeView === 'calendar' ? (
          <CalendarPage initialMode={diaryToolMode} />
        ) : activeView === 'memory' ? ("""
new_calendar_branch = """        ) : activeView === 'memory' ? ("""

if old_calendar_branch in code:
    code = code.replace(old_calendar_branch, new_calendar_branch, 1)
    fixes += 1
    print("Fix 1a (remove calendar from ternary): OK")

# Add always-mounted CalendarPage right before the mobile-bottom-fade div
old_bottom_fade = """      <div className={`mobile-bottom-fade ${activeView === 'chat' ? 'active' : ''}`} aria-hidden="true" />"""
new_bottom_fade = """      <div style={{ display: activeView === 'calendar' ? undefined : 'none' }}>
          <CalendarPage initialMode={diaryToolMode} />
        </div>
      <div className={`mobile-bottom-fade ${activeView === 'chat' ? 'active' : ''}`} aria-hidden="true" />"""

if old_bottom_fade in code:
    code = code.replace(old_bottom_fade, new_bottom_fade, 1)
    fixes += 1
    print("Fix 1b (add always-mounted CalendarPage): OK")

# --- Fix 2: Move loading text to top of diary block ---
old_loading_section = """          <section className="calendar-entry-card">
            {selectedEntry ? (
              <>
                <p className="calendar-entry-text">{selectedEntry.content}</p>
                {(selectedEntry.mood || selectedEntry.mood_score !== null) && (
                  <p className="calendar-entry-meta">
                    Mood: {selectedEntry.mood || 'neutral'}
                    {typeof selectedEntry.mood_score === 'number' ? ` · ${selectedEntry.mood_score.toFixed(2)}` : ''}
                  </p>
                )}
              </>
            ) : (
              <p className="calendar-empty-text">{selectedDiaryGenerating ? 'Generating diary...' : diaryLoading ? 'Loading diary...' : 'No diary entry for this selection yet.'}</p>
            )}
          </section>"""

new_loading_section = """          {(diaryLoading || selectedDiaryGenerating) && !selectedEntry && (
            <p className="diary-loading-hint">{selectedDiaryGenerating ? 'Generating diary...' : 'Loading diary...'}</p>
          )}
          <section className="calendar-entry-card">
            {selectedEntry ? (
              <>
                <p className="calendar-entry-text">{selectedEntry.content}</p>
                {(selectedEntry.mood || selectedEntry.mood_score !== null) && (
                  <p className="calendar-entry-meta">
                    Mood: {selectedEntry.mood || 'neutral'}
                    {typeof selectedEntry.mood_score === 'number' ? ` · ${selectedEntry.mood_score.toFixed(2)}` : ''}
                  </p>
                )}
              </>
            ) : !diaryLoading && !selectedDiaryGenerating ? (
              <p className="calendar-empty-text">No diary entry for this selection yet.</p>
            ) : null}
          </section>"""

if old_loading_section in code:
    code = code.replace(old_loading_section, new_loading_section, 1)
    fixes += 1
    print("Fix 2 (move loading text to top): OK")

with open(filepath, "w", encoding="utf-8") as f:
    f.write(code)

print(f"\nDone: {fixes} fixes applied")

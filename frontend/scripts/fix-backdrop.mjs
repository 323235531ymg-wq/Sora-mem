import { readFileSync, writeFileSync, readdirSync } from 'node:fs'

for (const f of readdirSync('dist/assets')) {
  if (!f.endsWith('.css')) continue
  const p = `dist/assets/${f}`
  const css = readFileSync(p, 'utf8').replace(
    /-webkit-backdrop-filter:([^;}]+)/g,
    (m, v) => `${m};backdrop-filter:${v.trim()}`
  )
  writeFileSync(p, css)
}

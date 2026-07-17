import fs from 'node:fs'
import path from 'node:path'

const args = process.argv.slice(2)
const apply = args.includes('--apply')
const rootArg = args.find((arg) => !arg.startsWith('--'))
const deployRoot = path.resolve(rootArg || '/var/www/sora')
const indexPath = path.join(deployRoot, 'index.html')
const assetsDir = path.join(deployRoot, 'assets')

if (!fs.existsSync(indexPath) || !fs.existsSync(assetsDir)) {
  throw new Error(`Missing deployed index/assets under ${deployRoot}`)
}

const html = fs.readFileSync(indexPath, 'utf8')
const referenced = new Set(
  [...html.matchAll(/(?:src|href)=["']\.?\/?assets\/([^"'?#]+)["']/g)]
    .map((match) => match[1]),
)

if (referenced.size === 0) {
  throw new Error('No deployed assets were found in index.html; refusing cleanup')
}

const viteHashAsset = /^index-[A-Za-z0-9_-]+\.(?:js|css)$/
const candidates = fs.readdirSync(assetsDir)
  .filter((name) => viteHashAsset.test(name) && !referenced.has(name))
  .sort()

let bytes = 0
for (const name of candidates) {
  const target = path.join(assetsDir, name)
  const stat = fs.lstatSync(target)
  if (!stat.isFile() || stat.isSymbolicLink()) continue
  bytes += stat.size
  if (apply) fs.unlinkSync(target)
}

console.log(JSON.stringify({
  mode: apply ? 'apply' : 'dry-run',
  deployRoot,
  referenced: [...referenced].sort(),
  candidates,
  deleted: apply ? candidates.length : 0,
  bytes,
}, null, 2))

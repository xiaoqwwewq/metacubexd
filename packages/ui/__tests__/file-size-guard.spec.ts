/**
 * Frontend file size guard — the counterpart of router-ui/tests/test_architecture.py.
 *
 * Rules (ratchet discipline: split first, never raise a limit):
 *   - every .vue/.ts file under packages/ui must stay <= MAX_LINES
 *     (1500 = largest upstream file 1265 + margin);
 *   - files already above the cap are frozen in file-size-baseline.json;
 *     a baseline entry must EQUAL the file's current line count: growth
 *     fails, and shrinking means lowering the entry in the same change
 *     (it may only go DOWN);
 *   - stale baseline entries (file gone, or already <= MAX_LINES) fail.
 *
 * Run: pnpm --filter @metacubexd/ui test:unit   (CI: unit-tests.yml)
 * Split plans: FILE-INVENTORY.md section 8.
 */
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

function resolveUiRoot(): string {
  // import.meta.url is not necessarily a file: URL inside vitest's jsdom
  // worker; fall back to the process cwd (vitest runs from packages/ui,
  // e.g. via pnpm --filter @metacubexd/ui test:unit).
  try {
    const u = new URL('../', import.meta.url)
    if (u.protocol === 'file:') return fileURLToPath(u)
  } catch {
    // fall through to cwd
  }
  return process.cwd()
}

const UI_ROOT = resolveUiRoot()
const BASELINE_PATH = join(UI_ROOT, '__tests__', 'file-size-baseline.json')
const MAX_LINES = 1500
const EXCLUDED_DIRS = new Set([
  'node_modules',
  '.nuxt',
  '.output',
  '.data',
  'dist',
  'coverage',
  'public',
  'assets',
  '__tests__',
  'e2e',
  'test',
])

export function countLines(text: string): number {
  if (text.length === 0) return 0
  return (text.endsWith('\n') ? text.slice(0, -1) : text).split('\n').length
}

function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name)
    if (statSync(p).isDirectory()) {
      if (!EXCLUDED_DIRS.has(name)) walk(p, out)
    } else if (/\.(?:vue|ts)$/.test(name)) {
      out.push(p)
    }
  }
  return out
}

function toRel(p: string): string {
  return relative(UI_ROOT, p).split('\\').join('/')
}

describe('frontend file size guard', () => {
  const baseline = JSON.parse(readFileSync(BASELINE_PATH, 'utf8')) as {
    files: Record<string, number>
  }
  const files = walk(UI_ROOT)

  it('baseline file is discoverable (run via pnpm --filter @metacubexd/ui test:unit)', () => {
    expect(
      existsSync(BASELINE_PATH),
      `baseline missing at ${BASELINE_PATH} — wrong cwd?`,
    ).toBe(true)
  })

  it('scans a sane number of files', () => {
    expect(files.length).toBeGreaterThan(100)
  })

  it('countLines matches wc -l semantics', () => {
    expect(countLines('')).toBe(0)
    expect(countLines('a')).toBe(1)
    expect(countLines('a\n')).toBe(1)
    expect(countLines('a\nb\n')).toBe(2)
    expect(countLines('a\nb')).toBe(2)
  })

  it('no file exceeds the global cap or its frozen baseline', () => {
    const offenders: string[] = []
    const lowerBaseline: string[] = []
    for (const p of files) {
      const rel = toRel(p)
      const frozen = baseline.files[rel]
      const limit = frozen ?? MAX_LINES
      const lines = countLines(readFileSync(p, 'utf8'))
      if (lines > limit) {
        offenders.push(
          `${rel}: ${lines} lines > limit ${limit}${frozen !== undefined ? ' (baseline)' : ''}`,
        )
      } else if (frozen !== undefined && lines < frozen && lines > MAX_LINES) {
        // Files that shrank to <= MAX_LINES are reported by the stale-entry
        // test below. Above the cap, shrinking is welcome but the ratchet
        // must move down in the same change.
        lowerBaseline.push(
          `${rel}: ${lines} lines < baseline ${frozen} — lower the baseline`,
        )
      }
    }
    expect(
      offenders,
      `giant files — split first, do not raise limits (FILE-INVENTORY.md §8): ${offenders.join('; ')}`,
    ).toEqual([])
    expect(
      lowerBaseline,
      `baseline moved down without updating file-size-baseline.json: ${lowerBaseline.join('; ')}`,
    ).toEqual([])
  })

  it('baseline has no stale or shrinkable entries', () => {
    const scanned = new Set(files.map(toRel))
    const stale = Object.keys(baseline.files).filter((k) => !scanned.has(k))
    const shrinkable = Object.entries(baseline.files)
      .filter(([, v]) => v <= MAX_LINES)
      .map(([k]) => k)
    expect(
      [...stale, ...shrinkable],
      'remove finished baseline entries (file gone, or already <= global cap)',
    ).toEqual([])
  })
})

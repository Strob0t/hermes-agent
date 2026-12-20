import assert from 'node:assert/strict'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { test } from 'vitest'

import { findStaleUseStore } from '../../../scripts/ci/usestore-stale-check.mjs'

const fixtures = path.join(path.dirname(fileURLToPath(import.meta.url)), 'fixtures', 'usestore-stale')

test('flags a bare useStore whose store is read through a helper', () => {
  const hits = findStaleUseStore({ files: [path.join(fixtures, 'bad.ts')] })

  assert.equal(hits.length, 1)
  assert.equal(hits[0].line, 6)
  assert.equal(hits[0].store, '$count')
  assert.equal(hits[0].fn, 'useDoubled')
  assert.match(hits[0].reader, /^readCount\(\)/)
})

test('accepts a useStore value passed into the computation, and an allowed site', () => {
  assert.deepEqual(findStaleUseStore({ files: [path.join(fixtures, 'good.ts')] }), [])
})

import { describe, expect, it } from 'vitest'
import { diffLineKinds } from './DiffView'

describe('diffLineKinds', () => {
  it('treats --- and +++ as headers only before the first hunk of each file', () => {
    const lines = ['diff --git a/q.sql b/q.sql', '--- a/q.sql', '+++ b/q.sql', '@@ -1 +1 @@', '--- old comment', '+++ new heading', ' same', 'diff --git a/b b/b', '--- a/b']
    expect(diffLineKinds(lines)).toEqual(['file', 'file', 'file', 'hunk', 'del', 'add', 'ctx', 'file', 'file'])
  })
})

import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { runInNewContext } from 'node:vm'
import { test } from 'node:test'

const require = createRequire(new URL('../../web/frontend/package.json', import.meta.url))
const ts = require('typescript')
const layout = {}
const source = readFileSync(new URL('../../web/frontend/src/lib/articleLayout.ts', import.meta.url), 'utf8')
runInNewContext(ts.transpileModule(source,{
  compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022},
}).outputText, {exports:layout, require:()=>({})})

const draft = {body:'甲\n\n乙\n\n丙', media:['cover','a','b','c','d']}
const anchors = {a:0, b:1, c:1, d:2}
const blocks = layout.articleBlocks(draft,anchors)
const patch = next => layout.blockPatch(next,'cover')

test('moving a paragraph groups its pictures and respects the opening illustration',()=>{
  const next = layout.moveGroup(blocks,1,layout.adjacentSlot(blocks,1,1))
  assert.equal(patch(next).body,'乙\n\n甲\n\n丙')
  assert.deepEqual({...patch(next).placements},{a:0,b:2,c:2,d:1})
  assert.deepEqual([...patch(next).media],['cover','a','d','b','c'])
  assert.equal(layout.adjacentSlot(blocks,1,-1),-1)
  assert.deepEqual({...patch(layout.moveGroup(next,3,layout.adjacentSlot(next,3,-1))).placements},anchors)
  assert.deepEqual({...patch(layout.moveGroup(blocks,2,7)).placements},{a:0,b:3,c:1,d:2})
})

test('pasted rearrangements retain unique anchors without guessing among repeated lines',()=>{
  assert.deepEqual({...layout.moveAnchors(draft.body,'丙\n\n甲\n\n乙',anchors)},{a:0,b:2,c:2,d:3})
  assert.deepEqual({...layout.moveAnchors('甲\n\n甲','甲\n\n乙',{b:2})},{b:2})
})

test('compressing body copy retains line breaks and images, leaving structured blocks intact',()=>{
  const compressed = patch(layout.combineParagraphs(blocks,4))
  assert.equal(compressed.body,'甲\n乙\n\n丙')
  assert.deepEqual({...compressed.placements},{a:0,b:1,c:1,d:1})
  const heading = layout.restyle(blocks,4,'## ')
  assert.equal(layout.combineParagraphs(heading,4),heading)
  assert.equal(patch(layout.restyle(heading,4,'> ')).body,'甲\n\n> 乙\n\n丙')
})

import type { Fields } from './skillsFlow'

function indices(value:unknown) {
  return Array.isArray(value) ? value.filter((n):n is number=>Number.isInteger(n) && n>=0) : []
}

export function citations(draft:Fields, paragraphs:string[]) {
  const refs=Array.isArray(draft.refs)?draft.refs:[]
  return {titleRefs:indices(draft.titleRefs),refs:paragraphs.map((_,i)=>indices(refs[i]))}
}

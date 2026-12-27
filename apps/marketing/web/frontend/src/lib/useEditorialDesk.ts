import { useEffect, useMemo, useState } from 'react'
import { request } from './api'

export type Version = {key:string; label:string; title:string; paragraphs:string[]; eligible:boolean; shelved:boolean; notes:Record<string,string|null>}
export type Article = {id:string; origin:'flow'|'archive'; genre:string; event:string; studio?:string; stamp:string;
  versions:Version[]; current:string; final?:string; sample?:string; history:{op:string; at:string; version:string; value?:string}[]}
export type Topic = {id:string; title:string; watch?:string}
type ColumnGoal = {id:string; title:string; target:number}
export type ColumnPlan = {
  snapshot:string
  base:ColumnGoal[]
  plugins:{id:string;title:string;enabled:boolean}[]
  enabled:string[]
}
export type Desk = {columns?:ColumnPlan;subscriptions?:{key:string;name:string}[];owner:{flowId:string; accountId:string; bindingGeneration:number};articles:Article[];topics:Topic[];
  directives:{genre:string;field:string;value:string}[];revision:number;flowRevision:number;grantRevision:number;snapshot:string}
export type Location = {accountId:string; flowId:string; generation:number|null}
export const endpoints=(accountId:string)=>'/api/skills-flow/editorial/desk?accountId='+encodeURIComponent(accountId)

export function useEditorialDesk({accountId,flowId,generation}:Location,enabled:boolean) {
  const [revision,refresh]=useState(0)
  const scope=useMemo(()=>({accountId,flowId,generation,enabled,revision}),[accountId,flowId,generation,enabled,revision])
  const [response,set]=useState<{scope:typeof scope; data?:Desk; error?:string}>()
  useEffect(()=>{
    let current=true
    if(!enabled || !flowId || !accountId) return
    request<Desk>(endpoints(accountId)+'&flowId='+encodeURIComponent(flowId)).then(next=>{
      if(!current) return
      if(next.owner.accountId!==accountId || next.owner.flowId!==flowId || next.owner.bindingGeneration!==generation)
        throw Error('栏目归属已变化，请重新打开。')
      set({scope,data:next})
    }).catch(e=>{if(current) set({scope,error:e instanceof Error ? e.message : '栏目读取失败'})})
    return ()=>{current=false}
  },[accountId,flowId,generation,enabled,scope])
  const result=response?.scope===scope ? response : undefined
  return {data:result?.data,error:result?.error || '', refresh:()=>refresh(n=>n+1)}
}

export type DeskState = ReturnType<typeof useEditorialDesk>

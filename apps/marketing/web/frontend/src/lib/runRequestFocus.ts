// Navigation hint only. The destination checks the loaded account, run and request.
let target: {account:string;run:string;request:string}|undefined
const eventName='sm-focus-run-request'

export function focusRunRequest(account:string,run:string,request:string){
  target={account,run,request}
  window.dispatchEvent(new Event(eventName))
}

export function listenForRequest(account:string,run:string,container:HTMLElement){
  function reveal(){
    if(!target||target.account!==account||target.run!==run)return
    const row=Array.from(container.querySelectorAll<HTMLElement>('[data-run-request]'))
      .find(element=>element.dataset.runRequest===target?.request)
    if(!row)return
    target=undefined
    const parent=row.closest('details')
    if(parent)parent.open=true
    const ids=row.querySelector('details')
    if(ids)ids.open=true
    row.focus({preventScroll:true})
    row.scrollIntoView({block:'center'})
  }
  window.addEventListener(eventName,reveal)
  reveal()
  return ()=>window.removeEventListener(eventName,reveal)
}

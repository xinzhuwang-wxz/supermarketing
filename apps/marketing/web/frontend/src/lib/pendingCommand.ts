/** Scope a pending command to its inputs without storing the form contents. */
export async function pendingCommandKey(namespace:string, inputs:unknown) {
  const bytes=new TextEncoder().encode(JSON.stringify(inputs));
  const digest=await crypto.subtle.digest('SHA-256',bytes);
  return namespace+':'+Array.from(new Uint8Array(digest),byte=>byte.toString(16).padStart(2,'0')).join('');
}

/** Read the recovery token when this browser profile has local storage. */
export function readPendingCommand(key:string):string|null {
  try {
    return localStorage.getItem(key);
  } catch (storageError) {
    void storageError;
    return null;
  }
}

/** Persist a recovery token, or remove it after the submission is acknowledged. */
export function storePendingCommand(key:string, token:string|null):void {
  try {
    if(token===null)localStorage.removeItem(key);
    else localStorage.setItem(key,token);
  } catch (storageError) {
    // The current view can still keep its command in memory.
    void storageError;
  }
}

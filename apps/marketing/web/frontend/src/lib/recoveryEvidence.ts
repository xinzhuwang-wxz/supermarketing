export function downloadRecoveryEvidence(result: unknown[], filename: string) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2) + '\n'], {
    type: 'application/json;charset=utf-8',
  }));
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  try { link.click(); }
  finally { window.setTimeout(() => URL.revokeObjectURL(url), 1000); }
}

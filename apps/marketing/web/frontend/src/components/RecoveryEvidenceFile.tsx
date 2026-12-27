import { useState } from 'react'

export default function RecoveryEvidenceFile({ multiple = false }: { multiple?: boolean }) {
  const [files, setFiles] = useState<string[]>([])
  return <span className="recovery-picker">
    <span>{multiple ? '选择对账文件' : '选择回执原件'}</span>
    <span aria-live="polite">{files.length > 1 ? `已选择 ${files.length} 份` : files[0] || '尚未选择文件'}</span>
    <input type="file" name={multiple ? 'files' : 'file'} accept=".json,application/json" multiple={multiple}
      required={multiple} onChange={event => setFiles(Array.from(event.target.files || [], file => file.name))}/>
  </span>
}

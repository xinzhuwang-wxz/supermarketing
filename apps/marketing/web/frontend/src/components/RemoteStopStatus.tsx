export type RemoteStop = {
  reason: string
  cancelRequestId?: string | null
  channelAcknowledgement?: {
    status: 'request_received' | 'original_not_found'
    remoteStopped: null
  } | null
}

export default function RemoteStopStatus({ stop }: { stop: RemoteStop }) {
  const status = stop.channelAcknowledgement?.status
  return <>
    <p>停止结果待核查</p>
    <details><summary>查看取消记录</summary>
      <p>{stop.reason}</p>
      {stop.cancelRequestId && <code>{stop.cancelRequestId}</code>}
    </details>
    <p>取消回执 · {status === 'request_received' ? '渠道已收到取消请求'
      : status === 'original_not_found' ? '渠道尚未找到原作业' : '待核回原渠道回执'}</p>
    <p>请在原渠道核对是否已停止，避免重复提交</p>
  </>
}

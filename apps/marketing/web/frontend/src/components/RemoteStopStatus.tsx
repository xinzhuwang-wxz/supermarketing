export type RemoteStop = {
  reason: string;
  cancelRequestId?: string | null;
  channelAcknowledgement?: {
    status: 'request_received' | 'original_not_found';
    remoteStopped: null;
  } | null;
};

export default function RemoteStopStatus({ stop }: { stop: RemoteStop }) {
  const status = stop.channelAcknowledgement?.status;
  return <>
    <p>远端停止待核查 · {stop.reason}</p>
    {stop.cancelRequestId && <p>原取消请求 {stop.cancelRequestId}</p>}
    <p>取消回执 · {status === 'request_received' ? '渠道已收到取消请求'
      : status === 'original_not_found' ? '渠道尚未找到原作业' : '待核回原渠道回执'}</p>
    <p>远端停止仍未确认</p>
  </>;
}

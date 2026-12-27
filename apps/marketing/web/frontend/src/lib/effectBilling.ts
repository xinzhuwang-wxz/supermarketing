export type EffectBilling = { status: string; quote: number; actual: number | null; bill: string | null };

export const billingLabels: Record<string, string> = {
  not_submitted: '未提交',
  unconfirmed: '待核账',
  zero_quote: '原请求明确零报价，未收到渠道账单',
  observed: '已核原账单',
  local: '本地人工',
  unreported: '未收到原账单',
};

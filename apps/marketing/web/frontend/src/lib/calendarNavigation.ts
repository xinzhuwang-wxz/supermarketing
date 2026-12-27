export type CalendarTarget = {
  accountId: string;
  scheduleId: string;
  operationId: string;
};

const schedulePrefix = '#/calendar/schedule/';
const identifier = /^(?:[a-f0-9]{32}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})$/;

export function calendarScheduleHref({ accountId, scheduleId, operationId }: CalendarTarget): string {
  return `${schedulePrefix}${accountId}/${scheduleId}/${operationId}`;
}

export function parseCalendarScheduleHash(hash: string): CalendarTarget | null {
  if (!hash.startsWith(schedulePrefix)) return null;
  const segments = hash.slice(schedulePrefix.length).split('/');
  if (segments.length !== 3 || !segments.every(segment => identifier.test(segment))) return null;
  const [accountId, scheduleId, operationId] = segments;
  return { accountId, scheduleId, operationId };
}


export type CalendarManuscriptTarget = { manuscriptId: string; variantId: string };

export function calendarManuscriptHref(manuscriptId: string, variantId: string) {
  return `#/calendar/manuscript/${manuscriptId}/${variantId}`;
}

export function parseCalendarManuscriptHash(hash: string): CalendarManuscriptTarget | null {
  const match = /^#\/calendar\/manuscript\/([a-f0-9]{32})\/([a-f0-9]{32})$/.exec(hash);
  return match ? { manuscriptId: match[1], variantId: match[2] } : null;
}

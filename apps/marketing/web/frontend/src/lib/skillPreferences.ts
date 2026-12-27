export interface SkillPreferences {
  targetAudience: string;
  tone: string;
  outputRequirements: string;
  avoidPhrases: string;
}

type PreferenceKey = keyof SkillPreferences;
const keys: PreferenceKey[] = ['targetAudience', 'tone', 'outputRequirements', 'avoidPhrases'];

export class PreferenceConflict extends Error {
  current: SkillPreferences;
  fields: PreferenceKey[];

  constructor(current: SkillPreferences, fields: PreferenceKey[]) {
    super('有其他窗口修改了相同的偏好，请逐项选择后再保存。');
    this.current = current;
    this.fields = fields;
  }
}

export function rebasePreferences(base: SkillPreferences, local: SkillPreferences, latest: SkillPreferences) {
  const draft = { ...local };
  for (const key of keys) if (base[key] === local[key]) draft[key] = latest[key];
  return draft;
}

interface PreferencesResponse {
  skill: string;
  preferences: SkillPreferences;
  configured: boolean;
}

async function requestPreferences(skill: string, options?: RequestInit, scope?: string): Promise<PreferencesResponse> {
  const base = window.location.pathname.replace(/\/index\.html$/, '').replace(/\/$/, '');
  const response = await fetch(`${base}/api/skill/${encodeURIComponent(skill)}/preferences` + (scope ? '?scope=' + encodeURIComponent(scope) : ''), {
    cache: 'no-store', ...options,
  });
  if (!response.ok) {
    const detail = await response.json().then(body => body?.detail).catch(() => undefined);
    if (response.status === 409 && detail?.kind === 'skill_preferences_conflict' &&
        keys.every(key => typeof detail.current?.[key] === 'string') &&
        Array.isArray(detail.fields) && detail.fields.length &&
        detail.fields.every((key: PreferenceKey) => keys.includes(key))) {
      throw new PreferenceConflict(detail.current, detail.fields);
    }
    throw new Error(typeof detail === 'string' && detail || `请求失败（${response.status}）`);
  }
  return response.json() as Promise<PreferencesResponse>;
}

export function fetchSkillPreferences(skill: string, signal?: AbortSignal, scope?: string): Promise<PreferencesResponse> {
  return requestPreferences(skill, { signal }, scope);
}

export function saveSkillPreferences(skill: string, preferences: SkillPreferences, base?: SkillPreferences, scope?: string): Promise<PreferencesResponse> {
  return requestPreferences(skill, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(base ? { base, preferences } : preferences),
  }, scope);
}

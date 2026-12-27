import type { ApiSpec } from './api'
import type { SkillPreferences } from './skillPreferences'
import type { SettingsTarget } from '../components/SettingsPanel'

type Preparation = {
  target: SettingsTarget
  available: string
  guide: string
  placeholder?: string
  brief?: (input: string, preferences: SkillPreferences | null) => string
}

const services = new Map<string, Preparation>([
  ['ecom-details-image', {
    target: 'image', available: '可本地整理简报与提示词',
    guide: '首行写商品名称和外观，第二行可写一条已核实的卖点，其余行写画面限制。只在本机整理文字，不调用模型或出图。',
    placeholder: '例如，米白色陶瓷杯，圆形杯耳\n容量 300 mL\n不出现餐具',
    brief: productBrief,
  }],
  ['ai-image-gen', {
    target: 'image', available: '可先写画面要求',
    guide: '先记录主体、构图、比例和参考图授权范围，配置生图服务后再提交。',
  }],
  ['ai-video-gen', {
    target: 'video', available: '可先写镜头要求',
    guide: '先写下起止画面、运镜、时长和画幅，配置视频服务后再提交。',
  }],
  ['ai-music', {
    target: 'music', available: '可先写配乐要求',
    guide: '先记录用途、时长、情绪、乐器和是否需要人声。作曲需要音乐服务。',
  }],
  ['voice-clone', {
    target: 'speech', available: '可查看录音准备说明',
    guide: '先取得声音权利人的明确同意，写明用途和允许使用的服务，再准备安静环境下的单人清晰录音。此处未上传或核验样本。克隆需支持音色登记的服务。若改用公共音色，请在技能中心选择「配音（带字幕）」。',
  }],
  ['short-drama', {
    target: 'image', available: '可选已有镜头',
    guide: '新建关键帧需要生图服务。已有授权素材时，可勾选下方选项，使用已有镜头和本机音色。',
  }],
])

export function skillPreparation(name: string) {
  return services.get(name)
}

export function missingService(spec: ApiSpec | null) {
  const options = spec?.providers.map(provider => ({
    name: provider.name,
    missing: provider.keys.filter(field => field.required && !field.configured).map(field => field.label),
  }))
  if (!options?.length) return '请在服务设置中核对必填项。'
  const first = options.reduce((a, b) => a.missing.length <= b.missing.length ? a : b)
  if (!first.missing.length) return '请重新核对服务配置。'
  const subject = options.length === 1 ? '服务配置' : `请在下方选一个服务商。例如，${first.name}`
  return `${subject}还缺${first.missing.join('、')}。`
}

export function productBrief(input: string, preferences: SkillPreferences | null) {
  const [product, feature, ...other] = input.trim().split(/\r?\n/).map(line => line.trim())
  if (!product) return ''
  const style = '中性白底 #FFFFFF，深灰字 #242424，强调色 #266354。左上柔光、浅投影，四周留白 10%。保持实物颜色、比例和结构，统一无衬线字体和细线图标。'
  const avoid = ['不添加未提供的功能、认证、评分、销量或配件，不用蓝紫渐变、表情图标和水印。',
    preferences?.avoidPhrases.trim() && `避免表述「${preferences.avoidPhrases.trim()}」。`, ...other].filter(Boolean).join(' ')
  const common = [style, `商品为${product}。`, avoid].join(' ')
  const preferencesText = [
    ['目标读者', preferences?.targetAudience], ['语气', preferences?.tone], ['交付要求', preferences?.outputRequirements],
  ].filter(([, value]) => value?.trim()).map(([label, value]) => label + ' · ' + value?.trim()).join('\n')
  return [
    '商品视觉简报与提示词 · 待审文字稿 · 未出图',
    `商品 · ${product}\n${feature ? '卖点原文 · ' + feature : '卖点待补，本稿仅安排主图。'}`,
    preferencesText,
    '画面顺序与目的\n先用正面主图让买家认清外观。' + (feature ? '详情首屏再用一个图文标注说明卖点，便于判断是否合用。' : ''),
    '建议风格与限制\n' + style + '\n' + avoid,
    `01 主图 · 1:1 · 外观展示\n${common} 主体占画面高度约 75%，完整展示轮廓，无叠加文字。`,
    feature && `02 详情首屏 · 4:5 · 卖点图解\n${common} 侧前方近景占上方 60%，下方仅标注「${feature}」，不增写文案。`,
    '出图前核对\n核对商品资料、参考图使用授权、尺寸和平台要求。' + (feature ? '核实卖点依据，出图后放大至 200% 校对文字。' : '如需详情首屏，请在第二行补入已核实的卖点。'),
  ].filter(Boolean).join('\n\n')
}

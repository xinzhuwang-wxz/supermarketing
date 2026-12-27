import { useState } from 'react';
import { request } from '../lib/api';

type MediaTool = { state: 'ready' | 'missing' | 'error'; version: string | null };
type MediaCapabilities = {
  state: 'ready' | 'limited' | 'unavailable';
  source: 'configured' | 'system';
  tools: { ffmpeg: MediaTool; ffprobe: MediaTool };
  framehash: boolean | null;
  missingFilters: string[] | null;
};

const toolStatus = { ready: '可用', missing: '未找到', error: '无法运行' };
const capabilityStatus = { ready: '可用', limited: '部分能力可用', unavailable: '不可用' };

export default function CaptureMediaDiagnostics() {
  const [capabilities, setCapabilities] = useState<MediaCapabilities | null>(null);
  const [checking, setChecking] = useState(false);
  const [failed, setFailed] = useState(false);

  async function check() {
    setChecking(true);
    setFailed(false);
    setCapabilities(null);
    try {
      setCapabilities(await request<MediaCapabilities>('/api/capture/media-capabilities'));
    } catch {
      setFailed(true);
    } finally {
      setChecking(false);
    }
  }

  const videoReady = capabilities?.tools.ffmpeg.state === 'ready'
    && capabilities.tools.ffprobe.state === 'ready' && capabilities.framehash === true;
  return <fieldset aria-busy={checking}>
    <legend>本机媒体工具</legend>
    <button type="button" className="btn" onClick={() => void check()} disabled={checking}>检查本机媒体工具</button>
    {checking && <p role="status">正在检查本机媒体工具…</p>}
    {failed && <p role="status">暂时无法读取检查结果，请重新点击「检查本机媒体工具」。</p>}
    {capabilities && <div role="status">
      <p>{capabilityStatus[capabilities.state]} · {capabilities.source === 'configured' ? '启动时指定的媒体工具' : '系统 PATH'}</p>
      <ul>
        {Object.entries(capabilities.tools).map(([name, tool]) => <li key={name}>
          {name} · {toolStatus[tool.state]}{tool.version && ` · ${tool.version}`}
        </li>)}
      </ul>
      <p>{videoReady ? '当前视频验收所需工具已就绪。' : '当前视频验收需要 ffmpeg、ffprobe 和 framehash。'}
        framehash {capabilities.framehash === null ? '未能确认' : capabilities.framehash ? '可用' : '缺失'}。</p>
      <p>后续字幕与文字制作需要 ass、subtitles、drawtext。这些滤镜为当前验收的可选项。
        {capabilities.missingFilters === null ? '未能确认滤镜状态。' : capabilities.missingFilters.length
          ? `缺少滤镜 ${capabilities.missingFilters.join('、')}。` : '三个滤镜均可用。'}
      </p>
      {!videoReady && <p>请安装支持 framehash 的 FFmpeg，并让 ffmpeg 和 ffprobe 在服务的 PATH 中可执行。也可将 SUPERMARKETING_MEDIA_BIN 指向包含这两个工具的目录。重启 SuperMarketing 后重新检查，再重试视频验收。</p>}
      {videoReady && Boolean(capabilities.missingFilters?.length) && <p>如需后续制作，请使用包含这些滤镜的 FFmpeg 构建，重启 SuperMarketing 后重新检查。</p>}
    </div>}
  </fieldset>;
}

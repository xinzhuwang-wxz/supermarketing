---
name: batch-process
description: 用于批量处理同一目录内的图片、视频或音频，例如整批压缩图片、改画幅或转码。先列输入清单，确认目录范围和处理参数，逐文件输出到独立目录。按原清单报告成功、失败和跳过项，避免遗漏或覆盖原件。
layer: general
---

# 批量媒体处理

先用 batch_process.py list --dir source --type image 列出计划处理的文件，确认目录边界与重名情况。指定 image、audio 或 video，操作参数写在独立的 -- 后。输出选新的独立目录。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/shared/scripts/batch_process.py run --dir source --type image --op compress --out-dir converted -- --max-kb 500
```

对照最初清单核对成功、失败与跳过数，列明每个失败文件。抽查首尾文件的格式和尺寸，只重试确认未成功的项目。

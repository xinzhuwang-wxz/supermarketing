<!-- Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms. -->
# 分镜合成短视频的来源

原技能名为 auto-short-video，属 produce 层。上游 [ZJU-REAL/Easel](https://github.com/ZJU-REAL/Easel/tree/9eaec64a35858405dedacf8ab2627b53fe65b467) 将其标注为自研编排，并提及 [AIDC-AI/Pixelle-Video](https://github.com/AIDC-AI/Pixelle-Video)、[harry0703/MoneyPrinterTurbo](https://github.com/harry0703/MoneyPrinterTurbo) 和 [LuoGen-AI/LuoGen-agent](https://github.com/LuoGen-AI/LuoGen-agent)。

公开版的 SKILL.md 为 SuperMarketing 编写。SuperMarketing 根据公开版说明、命令行接口及短剧分镜数据格式独立编写 scripts/assemble.py，完整替换原脚本。以上项目列作历史致谢，公开版未引入其代码或素材。共用的检查点和路径工具来源见[共享声明](../../shared/NOTICE.md)。合成时调用用户系统安装的 [FFmpeg 和 ffprobe](https://ffmpeg.org/)，本目录未分发其二进制文件。

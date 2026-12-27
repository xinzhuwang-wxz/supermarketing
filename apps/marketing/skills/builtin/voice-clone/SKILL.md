---
name: voice-clone
description: 仅用于声音本人明确授权的音色登记和许可范围内的配音制作。核对样本来源、用途、保留期限、目标服务与费用，交付授权信息、音色引用及实际生成的音频。授权不明、已撤销或过期时停止上传和合成。
layer: produce
---

# 授权音色登记与配音

先确认本人授权、适用范围、样本期限、目标服务和费用。仅检查配置时用 voice_clone.py check。登记与合成分开授权，获准登记后才使用 enroll --sample 或服务所需的 --sample-url。已有音色先查原登记。

以下命令从营销应用目录运行。替换示例路径和参数，保留原件，输出另存到当前项目。

```sh
python skills/shared/scripts/voice_clone.py clone --voice-id VOICE_ID --text "核准后的文案" --output narration.wav
```

授权必须覆盖本次文稿、服务和用途。回查任务和音轨，逐句试听。缺授权时只整理本地台词和待核事项，不上传样本。

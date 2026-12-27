# 逐段计时校验

先核对试读音频对应当前分段逐字稿。已有逐段录音时，可用 `python3 skills/shared/scripts/audio_ops.py info <音频>` 读取时长。把确认后的实测秒数和已审核的镜头时间窗口写入 JSON，再从营销工作目录运行：

```sh
python3 skills/builtin/video-script/scripts/check_timing.py <计时方案.json>
```

所有输入时长为 JSON 数字，单位秒。以下方案中第一段在试读之外预留 0.4 秒停顿，第二段待试读。

```json
{
  "durationSeconds": 8,
  "segments": [
    {"start": 0, "end": 4, "speechSeconds": 2.7, "pauseSeconds": 0.4},
    {"start": 5, "end": 8, "speechSeconds": null}
  ]
}
```

- `start` 和 `end` 使用成片时间轴。按时间顺序排列，窗口不能重叠。段间空档保留，末段结束必须等于目标时长。片尾留白用单独的无口播段登记。
- `speechSeconds` 只填已核对的试读时长。缺省或 `null` 表示尚未计时。明确没有口播的段填 `0`。
- `pauseSeconds` 只填试读计时之外额外预留的停顿，省略时为 `0`。已经包含在试读时长中的停顿无需再计入。
- 报告中的秒数为十进制字符串。`gapBeforeSeconds` 是段前保留的空档，`remainingSeconds` 是窗口扣除口播和预留停顿后的余量。未实测段的余量为 `null`。
- 退出码 `0` 表示全部放得下，`1` 表示超时或方案有错误，`2` 表示仍有未实测段。超时段有负余量。修改口播后重新试读，修改窗口或预留停顿后按修订方案重新运行。

<p align="center">
  <img src="apps/marketing/web/frontend/src/assets/mark.svg" alt="" width="72" height="72">
</p>

<h1 align="center">SuperMarketing</h1>

<p align="center"><strong>A local-first editorial workspace for teams that manage multiple accounts.</strong></p>
<p align="center">Turn one brief into distinct stories, review each version, and use reader feedback to plan the next one.</p>

<p align="center">
  <a href="#quick-start"><strong>Quick start</strong></a> ·
  <a href="#try-the-offline-example"><strong>Offline example</strong></a> ·
  <a href="docs/skills.md">Skills</a> ·
  <a href="docs/architecture.md">Architecture</a> ·
  <a href="README.md">简体中文</a>
</p>

<p align="center">
  <a href="LICENSE"><img alt="Apache License 2.0" src="https://img.shields.io/badge/License-Apache_2.0-15594f?style=flat-square"></a>
  <a href="docs/operations.md"><img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-35668d?style=flat-square"></a>
  <a href="docs/operations.md"><img alt="Node.js 24.9+" src="https://img.shields.io/badge/Node.js-24.9%2B-417e43?style=flat-square"></a>
  <a href="docs/skills.md"><img alt="108 general skills" src="https://img.shields.io/badge/Skills-108-5751ad?style=flat-square"></a>
</p>

[![Switch accounts, pick a task and read the selected revision side by side](docs/assets/workspace.png)](docs/assets/workspace.png)

<p align="center"><em>Open the same revision in the <a href="docs/assets/work-mobile.png">mobile review view</a>. The library and sample accounts are fictional. The user interface is primarily in Chinese.</em></p>

## One brief, two audiences

A library is hosting a sound-mapping workshop. People reading the weekly bulletin want to know where to get a ticket. Families want to know what their children will do. Both posts share the time, location and capacity. Each has its own lead, illustrations and review history.

When the meeting point changes, an editor can locate the affected drafts, preserve a colleague’s edits and confirm the exact version ready for handoff. The workbench, AI assistant and workflow canvas refer to the same business records.

| Task | Workspace | What you can return to |
| --- | --- | --- |
| Define an audience | Accounts and profiles | Editorial rules, examples, delivery requirements and active versions |
| Develop a story | Ideas and library | Sources, assets, usage rights and related drafts |
| Edit together | Chat and manuscript studio | Proposed edits, revision comparisons and unresolved conflicts |
| Repeat a process | Workflow canvas | Inputs, run history, human checkpoints and recoverable outputs |
| Hand off a version | Publishing and calendar | Reviewed files, schedules and individual channel receipts |
| Plan the next piece | Improvement lab | Reader questions, measurement windows, trials and rollback history |

## Quick start

Clone the repository or unpack a source archive. From the project root, use **Python 3.12** and **Node.js 24.11** with matching development headers. The installer selects the pinned pnpm version. The first installation requires network access and native build tools.

```sh
PYTHON=python3.12 ./setup.sh --check
PYTHON=python3.12 ./setup.sh --skip-browser
apps/marketing/.venv/bin/supermarketing web
```

Open [the local workspace](http://127.0.0.1:7860/). Create an account under **账号**. For a WeChat Official Account, choose **仅在本机建档** to work without connecting it. Add a topic under **选题库** and select **建待审稿** to start a draft. A fresh workspace has no connected accounts. You can work manually without a model API key.

<details>
<summary>Browser integrations, media tools and operating systems</summary>

- For browser-based channels, omit `--skip-browser` or run `apps/marketing/.venv/bin/python -m playwright install chromium`.
- Install FFmpeg and ffprobe for audio and video production. Review credentials, fees and usage rights before sending material to an external model.
- Installation was tested on macOS arm64. The [operations guide](docs/operations.md) lists Linux prerequisites and Windows PowerShell entry points.

</details>

## Try the offline example

After installation, open another terminal in the repository root. This example uses a temporary workspace, so it runs without a web server, model or platform login.

```sh
apps/marketing/.venv/bin/python examples/library.py --output library-demo
```

| Fictional account | Focus of the second revision | Output |
| --- | --- | --- |
| 河湾馆讯 · Library bulletin | Where to pick up tickets | `library.zip` |
| 亲子共读 · Family reading | How children can draw a map of sounds | `family.zip` |

Extract each archive and open `article.html`. In `library-demo/summary.json`, the drafts share an idea ID and have distinct account and variant IDs. The example reopens the workspace and replays a request to verify that it produced only one revision. Approval is simulated. Nothing is submitted to a platform. Use a new destination directory on each run. [See the example →](examples/README.md)

## Inside the workspace

| Edit one revision | Inspect the workflow |
| --- | --- |
| [![Draft editor for the family account](docs/assets/studio.png)](docs/assets/studio.png) | [![Seven connected nodes with a human confirmation step](docs/assets/workflow.png)](docs/assets/workflow.png) |
| The second revision is awaiting review. Check the copy, media and source links on the right. | A seven-node brief template connects source collection, drafting, review and a human decision. |

### Work from the original file

Choose a source in the active account’s library to continue editing. The source version stays attached to the work.

- **Research figures** — Select a region on a PDF page, explain the axes, sample and limitations, then export an illustrated explanation or video.
- **Interviews** — Replay a subtitle interval, correct names and figures, and review the part that changed after replacing a voice segment.
- **Episodic video** — Select shots, edit captions and reuse series settings. After an interruption, resume the original job and verify its output.

## Channels and privacy

You can manage several accounts per platform and prepare manual handoffs for WeChat Official Accounts, WeChat Channels, Xiaohongshu, Douyin, Kuaishou, Bilibili, Zhihu, Juejin, Toutiao and X. **Online actions depend on the adapter and current account permissions.** This distribution supports preparation and manual handoff for Douyin. Looking up an original WeChat draft and reading an article report use separate permissions.

- Check **发布中心 → 渠道条件** to see available actions. The workbench records draft creation, delivery and confirmed publication separately. [Channel guide →](docs/channels.md)
- Records live on the machine running the workspace by default. External models and platforms receive the inputs you send to them. Keep credentials, browser profiles, real drafts and private skills outside your source distribution. [Security guide →](SECURITY.md)

The [offline channel exercise](docs/channels.md#隔离演练) tests review, handoff, receipt lookup and feedback with local fixtures.

## Documentation

| Goal | Guide |
| --- | --- |
| Install, run, back up and recover | [Operations](docs/operations.md) |
| Browse discovery, planning, creation, delivery and analytics tools | [108 general skills](docs/skills.md) |
| Add account requirements, editorial plugins or workflows | [Extensions](docs/extensions.md) |
| Understand business services, data ownership and DSH | [Architecture](docs/architecture.md) |
| Contribute or report an issue | [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) |

## License and credits

SuperMarketing is licensed under the [Apache License 2.0](LICENSE). It builds on the session and tool runtime of [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) and the editorial capabilities of [ZJU-REAL/Easel](https://github.com/ZJU-REAL/Easel). Upstream code and third-party components retain their own licenses and attribution. See [NOTICE](NOTICE) and [third-party notices](docs/third-party.md).

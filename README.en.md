<p align="center">
  <img src="apps/marketing/web/frontend/src/assets/mark.svg" alt="" width="68" height="68">
</p>

<h1 align="center">SuperMarketing</h1>

<p align="center"><strong>A local-first workspace where editors and agents run multiple content accounts</strong></p>
<p align="center">Turn one interview into several distinct pieces. Use what readers ask to plan the next shoot and the next story.</p>

<p align="center">
  <a href="#quick-start"><strong>Quick start</strong></a> ·
  <a href="#one-interview-three-accounts">Editorial walkthrough</a> ·
  <a href="docs/skills.md">Skills</a> ·
  <a href="docs/architecture.md">Architecture</a> ·
  <a href="README.md">简体中文</a>
</p>

<p align="center">
  <a href="LICENSE"><code>Apache-2.0</code></a> &nbsp;
  <a href="docs/channels.md"><code>10 platforms</code></a> &nbsp;
  <a href="docs/skills.md"><code>108 skills</code></a>
</p>

[![Editing a sound-mapping workshop story with the article list on the left and source and revision controls on the right.](docs/assets/studio.png)](docs/assets/studio.png)

<p align="center"><em>Edit text and move images in the article itself. Screenshots use a fictional library and the Chinese interface.</em></p>

## One story, three ways to work

An editor spots a date that conflicts with the organizer’s announcement. She corrects the date and asks an agent to add a link to the announcement. When she opens the story from the calendar that afternoon, she can see her edit, the agent’s citation and the version that went to production.

**SuperMarketing keeps the account, source material, assignment, draft and publication record together.** An editor or an agent can pick up a piece of work, see what has already happened and continue within the permissions for that account.

| Entry point | Start here when you want to… | Return to… |
| --- | --- | --- |
| **Workspace** | Triage the inbox, switch accounts, review a draft or schedule a handoff | The selected assignment, version and outstanding decision |
| **Agent chat** | Ask about a paragraph, a specific image or a time range in a recording | The cited material, proposed edit and scope of the assignment |
| **Workflow canvas** | Connect sources, skills, conditions and human decisions into a repeatable process | A particular run, its inputs, outputs and next step |

If the editor and agent both started from revision 3, independent changes can be merged. If they propose different dates for the same event, the editor sees the original and both alternatives. Permission to edit a draft is separate from permission to publish it.

## One interview, three accounts

A library is organizing a sound-mapping workshop. Its editors have one interview, photos of the library, field recordings and the official announcement.

| Account | Reader’s question | Piece | Source material |
| --- | --- | --- | --- |
| Library news | Where do we pick up a ticket? | Registration guide | Announcement, entrance photo, organizer interview |
| Family reading | How do we draw a sound? | Step-by-step cards | Close-ups of hands, instructions, finished map |
| Film club | Which is closer, the turning page or the ticking clock? | Short film | Continuous footage, location audio, captions |

### Decide what to make

Give each account an audience, editorial direction, examples, counterexamples and delivery requirements. Several accounts can belong to the same platform. Renaming one preserves its identity, permissions and past work.

Group files by shoot in the content library. Connect reader questions, source material and ideas to a campaign. Compare the available footage, missing shots, budget and review capacity before accepting, changing, combining or postponing the assignments.

[![The task inbox with a selected story, account, cover, inline images and a reading excerpt.](docs/assets/workspace.png)](docs/assets/workspace.png)

The task overview is the default home. You can choose content creation or chat instead. Selecting a task opens the relevant draft, source or delivery record. [See the mobile layout](docs/assets/work-mobile.png).

### A missing close-up holds up one piece

The second tutorial card needs a clear view of a child drawing the first mark. Check the original footage, try a crop or extract a frame. If the action is still unclear, ask for that specific shot. The newsletter and short film can go ahead.

When the photo arrives, confirm its use for the family account and replace the affected step. The editor can keep the finished text and recheck the new combination of words and images. A plan revision records what changed, which steps depend on it and which results can be reused.

### Check the actual deliverable

The account defines its recurring standards. The primary skill defines the form of the work. The current assignment can add specific requirements. A reference skill contributes a technique while the main assignment determines what must be delivered.

- For an article, check the body, summary, cover, inline images, captions, permissions and source links. The cover and inline images are counted separately.
- For cards and research material, inspect each step or return to a figure on the original PDF page to check its data and interpretation.
- For audio and video, return to the relevant time range, correct captions and compare the revised narration with the footage. Media operations require the corresponding tools or services.

<table>
<tr>
<td width="65%" valign="middle">

**Edit in place**

Click a paragraph to change it. Drag a picture or use the move controls on a phone. Switch to the publication preview to see the text, meeting point and map together.

**Find what changed**

Compare the source with a confirmed version. Filter to text changes to find a single edit to the sharing summary without reading the whole article again.

</td>
<td width="35%" align="center"><a href="docs/assets/work-mobile.png"><img src="docs/assets/work-mobile.png" width="222" alt="Registration instructions and a floor plan on a phone"></a></td>
</tr>
</table>

[Follow the campaign through a working week →](docs/playbook.md)

## Quick start

Use **Python 3.12**, **Node.js 24.9 or newer**, matching Node development headers and native build tools. The initial install requires network access. Clone the repository or choose **Code → Download ZIP** and extract the archive. Run these commands from its root.

```sh
PYTHON=python3.12 ./setup.sh --check
PYTHON=python3.12 ./setup.sh --skip-browser
apps/marketing/.venv/bin/supermarketing web
```

Open the [local workspace](http://127.0.0.1:7860/). Add an interview note under **选题库** (Ideas), choose **建待审稿** (Create draft) and edit it in **稿件工作室** (Studio). This manual path works without a model key or social account login.

<details>
<summary><strong>Produce two handoff packages offline</strong></summary>

After installation, run the following command. The web service can stay closed. Choose an output directory that does not yet exist.

```sh
apps/marketing/.venv/bin/python examples/library.py --output library-demo
```

Extract `library-demo/library.zip` and `library-demo/family.zip`, then open each `article.html`. The same idea becomes a notice about collecting tickets and a family story about drawing sounds. The example reopens both drafts, verifies that retrying an edit does not duplicate it and checks that neither account can modify the other account’s draft. Review is simulated. Nothing is submitted to a platform. [Example and expected results](examples/README.md).

</details>

<details>
<summary><strong>Connect models, browser integrations and media tools</strong></summary>

- Choose a provider in Settings and test the connection. Check which material may be sent to it. Search, writing, speech and video services have separate configuration.
- For browser automation, omit `--skip-browser` during setup or run `apps/marketing/.venv/bin/python -m playwright install chromium`.
- Audio and video processing require FFmpeg and ffprobe. PDF parsing is local by default. Selecting MinerU cloud parsing uploads that document.
- The installation was exercised on macOS arm64. See the [operations guide](docs/operations.md) for other environments, multiple instances and backups.

</details>

## Make a workflow from an editorial routine

For a recurring column, start from a template or a blank canvas. Connect the source, the step that turns notes into a story, a human decision and the destination.

[![A four-step workflow, with the interview notes and selected step settings visible.](docs/assets/workflow.png)](docs/assets/workflow.png)

**Try it before enabling it.** Inspect the actual inputs and outputs and specify where the workflow must wait for a person. A run keeps the versions of the workflow, skills, account rules and materials it used. A schedule firing, a run finishing and a draft arriving in the library are independent events.

The distribution includes two editorial profiles for source briefs and feature articles. Start with supplied material, then connect a writing model, independent review and scheduling as needed. If work stops midway, open the original run to find its last confirmed result.

[Configure a column or extend the workspace →](docs/extensions.md)

## Delivery and publication

Prepare drafts and manual handoffs for **WeChat Official Accounts, WeChat Channels, Xiaohongshu, Douyin, Kuaishou, Bilibili, Zhihu, Juejin, Toutiao and X**. Check online capabilities separately for each connector, account and authorization.

| Recorded state | What happens next |
| --- | --- |
| Reviewed | Check the target and revision, then schedule or export |
| Handed off | Submit through the platform and record the actual publication date and link |
| Saved to platform drafts | Preview it in the correct account and choose when to publish |
| Outcome unknown | Look up the original request before attempting another submission |
| Published | Match the work to its reporting window and reader feedback |

New workspaces use manual delivery. In the publication center, open **渠道条件** (Channel conditions) to inspect the available actions. An authorized WeChat account can save drafts and look up their status. This distribution supports creation, manual delivery and local records for Douyin. [Channel configuration and offline exercises](docs/channels.md).

## Decide what to change next

Several families ask where to collect tickets. Should the next story lead with the location, or should the next shoot include the entrance? One change affects writing. The other affects the material available to editors.

Attach feedback to the edition readers saw. Compare observations from the same window with the same denominator. Distinguish unique readers from views, and missing reports from observed zeroes. Corrections preserve the earlier record.

**Recursive self-improvement (RSI)** lets a team test a proposed method on comparable work. Run a blind comparison with the same inputs, model and budget. Track factual errors, time spent editing, adoption and cost. Limit the trial to the intended accounts and runs. A rollback changes what subsequent work uses while preserving the history of both methods.

| Scope | How changes take effect |
| --- | --- |
| L1 preferences, L2 strategy, L3 skills, L4 workflows | Trials and adoption stay within explicit limits on scope, budget, time and quality |
| L5 system capabilities, L6 evaluation and experiments | A person reviews the specific revision and decides whether to approve it |

[From a reader’s question to a controlled trial →](docs/methods.md)

## How the system fits together

| Responsibility | Question | Durable records |
| --- | --- | --- |
| Operations | Who are we serving? | Accounts, briefs, permissions and editorial decisions |
| Knowledge | What can we use? | Originals, excerpts, facts, usage rights and examples |
| Planning | Which assignments should go ahead? | Candidates, allocation decisions, budgets and plan revisions |
| Execution | Which version did we deliver? | Assignments, runs, reviews, packages and platform receipts |
| Improvement | What should change next time? | Observations, corrections, independent comparisons and rollback points |

SuperMarketing owns these business records and permissions. DeepSeek Harness (DSH) runs sessions, subtasks, tools and scheduled dispatch. Closing a chat leaves the work and its outstanding requests available in the workspace.

The detailed guides are in Chinese. [Architecture and source map](docs/architecture.md) · [108 skills](docs/skills.md) · [Operations and recovery](docs/operations.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## License and credits

SuperMarketing is licensed under the [Apache License 2.0](LICENSE). It builds on the session and tool runtime of [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) and the content production capabilities of [ZJU-REAL/Easel](https://github.com/ZJU-REAL/Easel). Upstream code, assets and third-party components retain their own licenses and attribution. See [NOTICE](NOTICE) and [third-party notices](docs/third-party.md).

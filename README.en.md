<p align="center">
  <img src="apps/marketing/web/frontend/src/assets/mark.svg" alt="" width="68" height="68">
</p>

<h1 align="center">SuperMarketing</h1>

<p align="center"><strong>An open-source system for people and AI agents to run multiple content accounts together</strong></p>
<p align="center">Plan, create and deliver content in a local-first workspace. Let reader feedback guide the next round.</p>

<p align="center">
  <a href="https://xinzhuwang-wxz.github.io/supermarketing/"><strong>Design &amp; Technical Documentation (中文)</strong></a> ·
  <a href="#design-principles">Design principles</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#quick-start"><strong>Quick start</strong></a> ·
  <a href="docs/playbook.md">Field guide</a> ·
  <a href="README.md">简体中文</a>
</p>

<p align="center">
  <a href="LICENSE"><code>Apache-2.0</code></a> &nbsp;
  <a href="docs/channels.md"><code>10 platforms</code></a> &nbsp;
  <a href="docs/skills.md"><code>108 skills</code></a>
</p>

## Design principles

A reader comments on a tutorial. “I can’t see what you’re doing in step two.” An editor goes through the original footage and finds a frame that shows exactly where to put your hands. A month later, an editor on another account spends half a day looking for the same kind of shot.

**Could the next camera operator know to get that close-up before the shoot begins?**

We think about editorial work on two timescales. Today, the team needs to make something useful for a particular audience. A few weeks from now, the same team needs to know which ideas deserve a follow-up, where it keeps losing time and which shot is worth an extra ten minutes on location.

SuperMarketing keeps these decisions and their outcomes together. Even as a team changes editors, models or workflows, the next person can still see why a choice was made, which version reached readers and how they responded. Three design choices follow from that goal.

- **Accounts persist. Agents work on demand.** Each account has its own audience, goals, editorial examples and permissions. One research assignment can serve several accounts. Several agents can contribute to different assignments for one account.
- **Keep the goal stable and the plan open to revision.** The goal is a set of cards that readers can follow. Whether to crop a photo, extract a video frame or ask for a new shot depends on the material available.
- **Version the work and the method separately.** Replacing a picture changes this edition. Turning that edit into a rule for future tutorials calls for a comparison, a limited trial and a way back to the earlier method.

## Architecture

The workspace, agent chat and workflow canvas operate on the same accounts, assignments, assets and editions. They use the same business services. **Each kind of record has an owner. Other modules refer to that record when they need it.**

```mermaid
flowchart TB
    W["Workspace"] --> S["Shared services<br/>Account · Version · Access"]
    A["Agent chat"] --> S
    F["Workflow canvas"] --> S
    S --> O["Operations<br/>Accounts and goals"]
    S --> K["Knowledge<br/>Facts and assets"]
    S --> D["Decisions<br/>Priorities and plans"]
    S --> E["Execution<br/>Create and deliver"]
    S --> I["Improvement<br/>Evaluate and test"]
    O & K & D & E & I --> R[("Records and revisions")]
    classDef entry fill:#edf3ff,stroke:#7796ca,color:#1f3b60
    classDef core fill:#11594e,stroke:#11594e,color:#fff
    classDef domain fill:#e5f5f0,stroke:#559d8d,color:#154c41
    classDef system fill:#f7f8fb,stroke:#8a9aae,color:#263f58
    class W,A,F entry
    class S core
    class O,K,D,E,I domain
    class R system
```

All five responsibilities can run on one machine. Here is how each contributes to the tutorial.

| The decision each module supports | Records it keeps |
| --- | --- |
| **[Operations](apps/marketing/easel/account_packages.py)**<br/>Who is the tutorial for, and what should they be able to do? | Account profile, campaign goals, delivery requirements and permissions |
| **[Knowledge](apps/marketing/easel/asset_knowledge.py)**<br/>Where in the footage is the action visible? Who may use it? | Source version, time range, annotations and usage rights |
| **[Decisions](apps/marketing/easel/work_allocation.py)**<br/>Do we have enough to proceed? Which pieces have priority? | Alternatives, allocation decisions, budget and review capacity |
| **[Execution](apps/marketing/easel/work_runs.py)**<br/>Which shot was used in which edition? Where did it go? | Plan revisions, actual inputs, reviewed edition and channel receipts |
| **[Improvement](apps/marketing/easel/improvement_trials.py)**<br/>Does adding a close-up to the shot list reduce rework? | Comparable samples, trial results, scope and rollback version |

**Share observations. Evaluate each use in context.** An annotation can say that a hand movement is visible between seconds 12 and 18. For a brand story, an editor might judge the shot by its composition and mood. For a tutorial, the action must be clear. Each account also needs permission for its intended use. Two accounts can use the same footage and keep separate edits, approvals and delivery histories.

### Why accounts, assignments and sessions are separate

DeepSeek Harness (DSH) runs agent sessions, subtasks, tools and scheduled dispatch. SuperMarketing keeps the assignment, plan, work product, approval and platform receipt. A session can end while the team waits for a new shot. When it arrives, an editor or another agent can resume the original assignment.

| Record | How it changes |
| --- | --- |
| [Work item](apps/marketing/easel/work_allocation.py)<br/>`workId` | Defines the audience, goal and completion criteria. Each independent deliverable gets its own work item. |
| [Run](apps/marketing/easel/work_runs.py)<br/>`runId` | Pins the primary inputs, account rules and method version. Switching to a different set of inputs or a new method starts a new run. |
| [Plan revision](apps/marketing/easel/work_run_plan.py)<br/>`planRevision` | Records the steps and dependencies for this run. Revise the plan when a gap appears, a tool changes or a step needs to wait. |
| [Context manifest](apps/marketing/easel/node_context.py)<br/>`manifestId` | Captures the facts, excerpts and rules used at a particular step. Research, production and review each keep their own input record. |

**Snapshots explain past decisions. Current permissions govern the next action.** An older draft retains the version of a photo it used. If someone withdraws permission to use that photo, delivery must check the new restriction.

This separation also shapes how the system scales. A larger account directory gives the planner more candidates. The planner narrows the list and weighs deadlines, budget, production resources and time available for human review. Model, browser and rendering resources follow active work. Idle accounts retain their history without keeping a session open.

[The five domains of SuperMarketing](https://xinzhuwang-wxz.github.io/supermarketing/#/system-map) · [Data ownership and source map](docs/architecture.md)

## How people and agents collaborate

People and agents can initiate, take over and finish work. **A delegation can be as narrow as one draft.** An editor can ask an agent to add a citation while she edits the copy. Editing a draft, sending material to a provider and submitting to a platform have separate permissions.

[![An editor opens a draft from the task overview and checks the account, cover, inline images and review status.](docs/assets/workspace.png)](docs/assets/workspace.png)

| Entry point | What the next participant can pick up |
| --- | --- |
| **Workspace**<br/>Triage, edit and review | Account, specific revision, schedule and outstanding actions |
| **Agent chat**<br/>Research and propose edits | The cited passage, image or time range, the proposal and its rationale |
| **Workflow canvas**<br/>Design and test a method | Active workflow version, step outputs and decisions awaiting a person |

Suppose an editor and an agent both start from revision 3. The editor corrects the date and the agent adds the source link. Independent edits can merge. If they supply conflicting dates, the editor can compare the original, the current draft and the proposed change before deciding.

[![The document editor shows the article, movable images, original material and revision history.](docs/assets/studio.png)](docs/assets/studio.png)

<p align="center"><em>Edit a formatted document in place. Move paragraphs and pictures, compare the source with the final copy, or filter to text changes.</em></p>

<details>
<summary>See the mobile article preview</summary>

<p align="center"><img src="docs/assets/work-mobile.png" width="300" alt="Checking a library event notice and its floor plan on a phone"></p>

</details>

### A workflow defines a method. A plan describes this run.

Arrange nodes freely, connect dependencies and decide where branches and human input are needed. Saving a draft, testing it and enabling a version are separate actions. Each run keeps the version it actually used.

[![The canvas connects interview notes, a human decision and a draft ready for review.](docs/assets/workflow.png)](docs/assets/workflow.png)

Consider a library event. The newsletter, family reading group and film club share an interview and an announcement. They produce a registration guide, illustrated instructions and a short film. A missing close-up holds up the instructions. A new event date affects every edition that cites the old date. **The actual inputs to each piece determine which results can be reused.**

Completion depends on what the team agreed to deliver. A draft is ready when the editor can open the text and images in the library. A publication goal needs evidence from the platform. Scheduled dispatch, run completion, draft creation, a platform save and public availability each have a separate record. After a connection drops, check the original request before resubmitting.

[Turn a notice into a draft for review](https://xinzhuwang-wxz.github.io/supermarketing/#/editorial-desk) · [Follow three accounts through a working week](docs/playbook.md)

## How the system improves its own methods

We call this process **recursive self-improvement (RSI)**. The system can propose changes to the way it works and use subsequent work to evaluate them. A popular post or a single edit gives the team a question to investigate.

The reader’s comment about step two suggests two very different experiments.

```mermaid
flowchart LR
    Q["Readers struggle<br/>to see step two"] --> A{"Is there a usable<br/>close-up?"}
    A -->|Yes| S["Change shot selection"]
    A -->|No| P["Revise the shot list"]
    S --> B["Blind review using<br/>the same footage"]
    P --> C["Track missing shots<br/>and rework on new shoots"]
    classDef start fill:#11594e,stroke:#11594e,color:#fff
    classDef choice fill:#edf3ff,stroke:#7796ca,color:#1f3b60
    classDef task fill:#e5f5f0,stroke:#559d8d,color:#154c41
    class Q start
    class A choice
    class S,P,B,C task
```

**Decide what a fair comparison looks like first.** To compare two selection methods, give them the same footage, task, criteria and budget. Hide the method names during review. Record whether the action is clear, whether the image is usable and how much editing time and money each option takes. Evaluating a shot list requires new footage and a record of missing shots and reshoots.

Faster production and better reader comprehension are separate findings. Production records can establish the first. The second requires reader feedback tied to published editions, comparable reporting windows and consistent denominators. Missing measurements stay unknown. When the evidence is inconclusive, keep the original method.

| Level | How a change takes effect |
| --- | --- |
| L1 memory and preferences, L2 content strategy, L3 skills, L4 workflows | Supported methods can be authorized for trial, adoption or rollback within limits on account scope, runs, time, budget and quality |
| L5 system capabilities, L6 evaluation and experiments | An independent reviewer decides on a specific revision. Approval is recorded separately from deployment and permission changes |

A trial applies only to new work in its scope. It can pause or roll back if quality slips or spending exceeds the agreed limit. Earlier pieces keep their original method versions. Changing a writing method grants no additional publishing rights. A change to the scoring criteria requires its own approval.

[From reader feedback to blind review, trials and rollback →](docs/methods.md)

## Quick start

Prepare **Python 3.12**, **Node.js 24.9 or later**, matching Node development headers and native build tools. The first install requires network access. Clone the repository or choose **Code → Download ZIP**, extract it and run the following commands from the project root.

```sh
PYTHON=python3.12 ./setup.sh --check
PYTHON=python3.12 ./setup.sh --skip-browser
apps/marketing/.venv/bin/supermarketing web
```

Open the [local workspace](http://127.0.0.1:7860/). The task overview is the default home. In **选题库** (Ideas), enter an interview note, choose **建待审稿** (Create draft) and save an edit in **稿件工作室** (Studio). This manual path works without a model key or a platform login.

### Produce two handoff packages from one idea

The offline example uses fictional material and simulated review. It runs without the web server or a connected channel. Choose an output directory that does not yet exist.

```sh
apps/marketing/.venv/bin/python examples/library.py --output library-demo
```

| Output | Second-edition title |
| --- | --- |
| `library-demo/library.zip` | 周六来画声音地图，先到一楼领号 |
| `library-demo/family.zip` | 闭上眼睛，你能画出图书馆吗？ |

Extract each archive and open `article.html`. The newsletter leads with ticket collection. The family edition asks children to draw what they hear. Both use the same idea, with separate accounts and revisions. The script reopens the records and checks that edits survive, retries do not duplicate writes and one account cannot access the other’s draft. [Example and expected results](examples/README.md)

<details>
<summary><strong>Models, browsers and media tools</strong></summary>

- Test a model in Settings with public material before deciding which inputs to send. Search, speech and video services have separate configuration.
- For browser automation, omit `--skip-browser` during setup or run `apps/marketing/.venv/bin/python -m playwright install chromium`.
- Audio and video processing require FFmpeg and ffprobe. PDF parsing is local by default. Selecting MinerU cloud parsing uploads that document.
- The tested environment is macOS arm64. See the [operations guide](docs/operations.md) for other environments, startup, separate instances and backup commands.

</details>

## Capabilities and channels

The distribution includes [108 general-purpose skills](docs/skills.md) covering research, planning, writing, multimedia production, delivery, analytics and supporting tasks. Start with the source brief or feature article profile. Account rules define recurring standards, the primary skill defines the deliverable and each assignment can add requirements. Checks apply to the actual text, images, placement, sources and files.

Prepare drafts and manual handoff packages for **WeChat Official Accounts, WeChat Channels, Xiaohongshu, Douyin, Kuaishou, Bilibili, Zhihu, Juejin, Toutiao and X**. One platform can have multiple accounts.

**New workspaces default to manual delivery.** Open **发布中心 → 渠道条件** (Publication Center → Channel conditions) to see what an account can do online. An authorized WeChat account can save platform drafts and check their status. This distribution supports production, manual handoff and local record checks for Douyin. [Channel coverage and setup](docs/channels.md)

## Development and extensions

The workspace uses React and TypeScript. The application services use Python and FastAPI. Sessions, operational data and outputs stay on the host by default. Connected services receive the inputs you send them. Keep credentials, login profiles and real editorial material out of source control. Add access controls and transport protection before exposing the workspace to multiple users.

**Skills describe methods. Tools perform actions. Business services own the results.** Start a new column by defining its inputs, output requirements and skills. Extend a tool or service when the column needs a new processing capability or channel action.

| Area | Start here |
| --- | --- |
| Business objects, data scope and request ownership | [Domain model](apps/marketing/easel/operating_model.py) · [Service composition](apps/marketing/web/marketing_platform.py) |
| Pages, navigation and workspace entry points | [Frontend](apps/marketing/web/frontend/) · [Page registry](apps/marketing/web/frontend/src/lib/pageNavigation.ts) |
| Agents, workflows and columns | [DSH plugins](apps/marketing/dsh/) · [Workflow service](apps/marketing/easel/skills_flow/) · [Extension guide](docs/extensions.md) |
| Storage and recovery | [Operations and backups](docs/operations.md) · [Data security and reporting](SECURITY.md) |

We welcome reproducible issues, workflows, skills and code contributions. Use fictional or authorized material and describe the change a user can observe. The interface and detailed guides are in Chinese. [Contributing](CONTRIBUTING.md)

## License and credits

SuperMarketing is licensed under the [Apache License 2.0](LICENSE). It builds on the session and tool runtime of [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) and the content production capabilities of [ZJU-REAL/Easel](https://github.com/ZJU-REAL/Easel). Upstream code, assets and third-party components retain their licenses and attribution. See [NOTICE](NOTICE) and [third-party notices](docs/third-party.md).

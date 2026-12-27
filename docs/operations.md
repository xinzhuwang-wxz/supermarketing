# 安装与运行

## 环境

使用 Python 3.12、Node.js 24.9 以上和与当前 Node 匹配的开发头文件。源码包固定 pnpm 11.28.5。原生组件需要编译工具链，macOS 可使用 Command Line Tools，Linux 需有 C/C++ 编译器和 make。音视频操作另需 FFmpeg 与 ffprobe。首次安装会下载依赖，请预留数 GB 空间。

在根目录检查版本和头文件。安装器优先使用 uv，也可以使用 Python 自带的 venv 与 pip。

```sh
PYTHON=python3.12 ./setup.sh --check
PYTHON=python3.12 ./setup.sh --skip-browser
apps/marketing/.venv/bin/supermarketing web
```

`--check` 只检查前置环境。安装会构建宿主、营销插件、Python 环境和 React 前端。浏览器渠道还需要 Chromium，可执行 `apps/marketing/.venv/bin/python -m playwright install chromium`。手工交付及[离线案例](../examples/README.md)可先使用。

Windows PowerShell 入口为 `.\setup.ps1 -Check`、`.\setup.ps1 -SkipBrowser` 与 `.\apps\marketing\.venv\Scripts\supermarketing.exe web`。发布前的整机安装验证使用 macOS arm64，其他平台仍需对应环境验证。

## 启停

默认工作台在 [127.0.0.1:7860](http://127.0.0.1:7860/)，DSH 使用另一个回环端口 7861。前台模式下按 Ctrl+C 退出。也可使用网关管理命令。运行同一实例时保留相同的环境变量。

```sh
SM=apps/marketing/.venv/bin/supermarketing
"$SM" gateway start
"$SM" gateway status
"$SM" gateway logs --lines 30
"$SM" gateway stop
```

运行第二份实例时，为它提供不同的端口、运行目录、经营目录和输出目录。下例使用新目录，保留其中的记录。不要在多个实例中同时打开同一平台浏览器资料。

```sh
export SUPERMARKETING_RUNTIME_DIR="$HOME/sm-workspace/second"
export SUPERMARKETING_OPERATIONS_DIR="$SUPERMARKETING_RUNTIME_DIR/operations"
export SUPERMARKETING_OUTPUTS_DIR="$SUPERMARKETING_RUNTIME_DIR/outputs"
apps/marketing/.venv/bin/supermarketing web --port 8760 --dsh-port 8761
```

## 数据在哪里

| 数据 | 默认位置 |
| --- | --- |
| 本机服务状态、会话和附件 | `.supermarketing/` |
| 经营账号、绑定引用、任务、工作流和观测 | `.supermarketing/operations/` |
| 成品、原稿、发布回执和日历 | `apps/marketing/outputs/` |
| 个人配置、浏览器登录 | 运行目录、受限账号目录和本机浏览器目录。个别适配器会读取 `apps/marketing/.env`。 |

使用「设置 → 后台运行」查看未结操作、待人工和费用。遇到失联的请求，用原操作编号查回。当前服务未启动时查看端口、运行目录权限和构建产物，再看最近的本地服务日志。

## 备份、验证与恢复

先停止要备份的实例。选择与运行目录、经营目录和输出目录互不嵌套的归档位置。不要把备份放入源码仓库或对外共享。

```sh
SM=apps/marketing/.venv/bin/supermarketing
ARCHIVE="$HOME/sm-backups/library"
"$SM" recovery snapshot --archive "$ARCHIVE"
"$SM" recovery verify-archive --archive "$ARCHIVE"
"$SM" recovery restore --archive "$ARCHIVE" --target "$HOME/sm-restore/library"
```

在独立目录核对快照时间、原稿版本、会话和未结操作。恢复实例的对外动作可能处于冻结状态。检查 `recovery reconcile --help` 和应用内的诊断，按原证据逐项处理。仅在明确指定接管实例后转移写权限。请单独妥善保管授权清单、浏览器登录和凭据，并在恢复后核实实际主体。

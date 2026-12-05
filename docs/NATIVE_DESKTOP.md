# 桌面安装与构建


## 显示名称

当前显示名称为 CIRA。更名时修改 [brand.json](../src/cira/resources/brand.json)，重新构建前端和桌面包，并运行 `python scripts/build_persona_prompts.py` 更新独立提示词。Windows 安装器构建从同一文件读取 `AppDisplayName`。应用 ID、安装和数据目录、快捷方式路径及命令名属于升级兼容标识。

## 源码启动

在仓库根目录打开 `Mac.command`、`Windows.cmd` 或 `Linux.sh`。启动器优先使用已有 Python 3.11+ 或 uv；需要时自动准备 uv 与 Python 3.12，并在 `.cira-desktop-venv` 安装应用。

首次运行需要联网，后续运行复用依赖。手动安装命令见 [README](../README.md)。

| 平台 | 桌面运行环境 |
| --- | --- |
| macOS | 系统 Cocoa / WKWebView |
| Windows | .NET Framework 与 Microsoft WebView2 Runtime |
| Linux | 图形桌面、PySide6 / QtWebEngine 及系统图形库 |

Ubuntu 22.04 的 Qt 系统依赖可通过以下命令准备：

```sh
sudo apt-get update
sudo apt-get install -y libegl1 libopengl0 libxkbcommon-x11-0 libxcb-cursor0 libnss3 libasound2
```

## 原生安装包

从仓库 [Actions → Native desktop](https://github.com/lucian-dw/cira/actions/workflows/desktop.yml) 的成功构建下载对应系统产物，完整解压后打开：

| 平台 | 入口 |
| --- | --- |
| macOS | 打开 DMG，将 `CIRA.app` 拖入 Applications |
| Windows | 运行 `CIRA-版本-Windows-x86_64-Setup.exe` |
| Linux | `CIRA/CIRA` |

原生安装包为超轻量原生桌面客户端（约 1.5–2 MiB），内置原生 GUI 启动壳、完整前端界面、核心后端源码与 SSH 部署载荷。首次打开时在系统原生进度窗口中自动通过官方 `uv` 准备独立 Python 3.12 与科学计算环境（无需本机预装 Python，网络受限时自动回退国内镜像），后续每次启动完全离线秒开。Windows / Linux 的可执行文件与相邻 `_internal` 目录共同组成应用；macOS 本地构建采用临时签名，首次打开可在系统设置中允许。

## 更新已有安装

关闭 CIRA 后运行新版安装包：

- **Windows**：运行新版 Setup，覆盖用户目录中的 CIRA，开始菜单继续使用原入口。
- **macOS**：打开新版 DMG，将 CIRA 拖到 Applications，选择「替换」。

应用与研究数据分别保存。升级沿用原 API、SSH、项目、会话、附件和实验记录；远程工作台在服务器独立更新。便携版先解压到一个新目录，再替换原应用目录。

Worker 与远程服务会核对启动时的代码身份：应用版本、代码位置及安装文件代次。空闲旧进程会被替换，并核验新进程回执；当前代次的进程直接复用。有会话、实验或后台命令执行时，保留进程与任务记录，界面提示「后台待更新」。等待任务结束或停止作业后，点击「更新后台」；远程部署则重试连接。

后续发行沿用同一个应用标识与数据目录，递增 `pyproject.toml`、Python 包与前端的版本号。`main` 推送后自动构建 Windows 安装器并验证覆盖安装；macOS 本机构建同时生成 ZIP 与 DMG。

## 在目标系统构建

先在 `frontend/` 执行 `npm ci` 和 `npm run build`。然后回到仓库根目录，在独立 Python 环境中运行：

```sh
# macOS / Windows（默认生成轻量原生薄壳包，约 1.5–2 MiB）
python -m pip install -e '.[desktop,dev]'
python scripts/build_desktop.py --smoke
```

如需构建完整离线自包含的 PyInstaller 大包，可额外传入 `--frozen`（需安装 `.[desktop-build,dev]`）。Linux 使用 `.[desktop-linux,dev]`。输出位于 `dist/`，构建目标采用当前主机的操作系统和 CPU 架构。

GitHub Actions 支持选择 Windows、macOS、Linux 或全部平台。构建流程生成界面、执行便携性检查、打包，并上传产物。

## 源码与远程部署包

`scripts/build_desktop.py` 还提供：

| 参数 | 产物 |
| --- | --- |
| `--source-only` | 完整源码启动包，含前端源码、维护工具与测试 |
| `--core-only` | Python 核心、已构建界面和知识资源 |
| `--payload-only` | SSH 安装所用的服务器载荷 |

服务器载荷包含 `pyproject.toml`、`src/cira/` 和 `knowledge/`。SSH 向导负责传输、安装、启动服务与建立隧道。CT / USCT 在各自的数值环境中安装，通过工作台关联。

## 运行检查

`--smoke` 检查打包后命令入口。在图形桌面上可进一步检查窗口加载：

```sh
# Linux；macOS 使用 dist/CIRA.app/Contents/MacOS/CIRA
dist/CIRA/CIRA --support-dir /tmp/cira-window-check \
  --no-worker --smoke-test /tmp/cira-window-check.json
```

Windows 使用 `dist\CIRA\CIRA.exe` 与相应目录。窗口检查记录写入指定 JSON 文件。模型与科学实验可随后按[使用指南](DESKTOP_USER_GUIDE.md)在目标环境验证。

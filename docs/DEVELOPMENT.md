# 源码维护

## 安装和启动

使用 Python 3.12 建立独立环境，在仓库根目录安装：

```sh
python -m pip install -e '.[desktop,dev]'
cira-desktop --support-dir ./development-workspace
```

Linux 安装 `.[desktop-linux,dev]`。该工作空间集中保存开发时的配置和运行记录；CT / USCT 使用各自的数值环境。

## 修改界面

前端使用 React、TypeScript 和 Vite，推荐 Node.js 24：

```sh
cd frontend
npm ci
npm run check
npm run build
npm test
```

构建更新 `src/cira/web/app/`，桌面加载这里的静态资源。Python 修改通过可编辑安装生效，重启工作台加载新模块。

需要热更新时，先启动开发 HTTP 服务，再运行 `npm run dev`。Vite 的 API 转发地址在 `frontend/vite.config.ts`。

## 浏览器开发服务

在仓库外或已忽略的开发工作区创建 `config.json`，将以下路径换成自己的绝对路径：

```json
{
  "workspace": "/absolute/path/development-workspace/state",
  "data_root": "/absolute/path/development-workspace/data",
  "knowledge_root": "/absolute/path/cira/knowledge",
  "project_roots": ["/absolute/path/project"],
  "api_enabled": false
}
```

```sh
cira --config /absolute/path/development-workspace/config.json desktop --port 8798
```

访问 `http://127.0.0.1:8798/`。原生 SSH 配对和工作空间切换使用 `cira-desktop` 窗口。

## 提示词与测试

运行时提示词在 `src/cira/resources/prompts/`。修改画像或通用表达规则后，生成配套的完整提示词：

```sh
python scripts/build_persona_prompts.py
```

已有会话保存各自的画像快照。新会话使用当前规则；既有会话可通过界面重新选择画像，维护时也可使用 `scripts/refresh_personas.py` 显式更新。

按修改范围运行测试：

```sh
python -m pytest tests/test_agent_runtime.py tests/test_answer_presentation_v2.py -q
```

Python 回归测试位于 `tests/`，前端测试位于 `frontend/tests/`。真实模型、SSH 和数值实验通过对应环境的工作台验收。

## 算法目录

发布包中的 `algorithm-index.json` 只保存发现与安装所需的简要条目，仓库与固定版本信息位于 `library-providers.lock.json`。完整原生参数由安装或关联时生成的版本快照提供，不再维护完整的静态参数表。修改适配层后检查目录状态、原生默认值与旧实验回放，见[目录与工具发现](tool-discovery.md)。

更新发布索引时，使用对应固定版本的源码及其 Python 环境：

```sh
python scripts/update_imaging_catalog.py /absolute/path/native-source --provider ct --python /absolute/path/native-env/bin/python --check
```

`--provider usct` 检查 USCT；去掉 `--check` 才写入紧凑索引。这个维护脚本不把完整参数契约重新打包进发布资源。

## 更新和构建

更新源码后安装依赖，重建前端，再重启工作台。部署了远程工作台时，同步更新服务器源码并重启其服务；桌面窗口随后加载服务器的新界面。

原生包构建入口为 `scripts/build_desktop.py`，见[桌面安装与构建](NATIVE_DESKTOP.md)。运行记录、配置和凭据存放在用户工作空间；Git 跟踪代码、资源、文档和可重复执行的测试。

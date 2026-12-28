# 🎭 QQ 拟人化角色扮演平台 (Character Studio)

基于 Python + FastAPI + NapCat (OneBot v11) 构建的独立高表现力拟人化 QQ 角色扮演平台（角色工坊 Character Studio）。

---

## 📁 目录结构概览

```text
e:/chatbot/
├── docs/                 # 项目设计、工作计划与工程规范文档
│   ├── 工作计划.md
│   ├── 重构思路.md
│   ├── 代码规范.md
│   └── 扩展功能-刷B站子代理设计.md
│
├── v1/                   # 核心运行代码（独立 FastAPI + NapCat + 角色工坊）
│   ├── core/             # 权限控制与事件类型定义
│   ├── database/         # SQLite 数据持久化、bge-m3 向量服务与酒馆角色卡解析
│   ├── engine/           # 拟人化核心驱动引擎（状态机、双擎记忆、分流、气泡拆分、表情包、视觉等）
│   ├── llm/              # 大模型客户端与能力探测
│   ├── onebot/           # NapCat OneBot v11 WebSocket 客户端与事件分发器
│   ├── web/              # FastAPI 控制面板与 Character Studio API 路由
│   ├── static/           # 角色工坊前端控制面板静态资源
│   ├── data/             # 运行时数据（首次运行自动生成，已由 .gitignore 排除）
│   ├── main.py           # 启动主入口
│   ├── stop.py           # 安全终止脚本
│   ├── requirements.txt  # Python 依赖清单
│   ├── 一键启动.bat       # 转发调用根目录一键启动
│   └── 一键关闭.bat       # 转发调用根目录一键关闭
│
├── napcat_setup/         # NapCat 原生离线内核（不含 QQ 本体，供新电脑一键安装）
├── .env.local.example    # 本地路径覆盖配置模板（可复制为 .env.local）
├── 安装NapCat.bat         # 新电脑一键安装 NapCat（从腾讯官方拉取 QQ + 组装本地 NapCat）
├── 一键启动.bat           # 跨机一键启动（自动检测 Python、补装依赖、联动 NapCat）
├── 一键关闭.bat           # 跨机安全关闭（仅清理 8080/3001 与 NapCat，不影响主号 QQ）
└── 启动NapCat.bat         # 单独探测并拉起 NapCat
```

---

## 💻 新电脑完整部署指南

### 1. 环境准备

| 组件 | 是否必需 | 用途说明 |
|:---|:---:|:---|
| **Python 3.9+** | **必需** | 运行后端服务与控制面板（安装时建议勾选 `Add Python to PATH`） |
| **NapCat（OneBot v11）** | **QQ 完整功能必需** | 对接 QQ 协议端；不装也能正常启动 Web 控制面板和网页试聊，但无法收发 QQ 消息 |
| **Ollama + `bge-m3`** | 可选 | 开启双擎语义向量记忆；未安装时自动无缝降级为关键词半衰期记忆 |

### 2. 一键安装并配置 NapCat（解锁 QQ 完整功能）
仓库已内置全离线 `napcat_setup/`（包含 NapCat 核心与兼容版 QQ 9.9.33-52230 分卷安装包，不含任何个人隐私）：
1. **一键离线安装**：在新电脑上双击根目录 [`安装NapCat.bat`](file:///e:/chatbot/安装NapCat.bat)，脚本会自动合并分卷、校验 SHA-256 并无损解包组装到项目目录 `NapCat/`（独立运行时，不影响电脑日常 QQ，且 `NapCat/` 已被 `.gitignore` 忽略）。
2. **扫码与开启 WebSocket**：安装完成后双击 [`一键启动.bat`](file:///e:/chatbot/一键启动.bat) 会自动拉起 NapCat，在弹出的窗口中用 **QQ 小号**扫码登录，并打开 NapCat WebUI（默认 `http://127.0.0.1:6099/webui`）添加一个 **OneBot v11 正向 WebSocket 服务**（端口 `3001`）。
3. **已有 NapCat 的电脑**：若本机已有现成 NapCat，无需重复安装，可将其放到 `C/D/E:\NapCat` 或复制 [`.env.local.example`](file:///e:/chatbot/.env.local.example) 为 `.env.local` 填写 `NAPCAT_BAT=你的路径\napcat.bat`。

### 3. 可选：配置本地 Ollama 双擎记忆
如需开启高维语义向量召回，安装 [Ollama](https://ollama.com/) 后执行：
```bash
ollama pull bge-m3
```
保持 Ollama 本地服务运行在 `http://localhost:11434` 即可。

---

## 🚀 启动与使用

1. **一键启动**：双击根目录 [`一键启动.bat`](file:///e:/chatbot/一键启动.bat)。
   - 脚本会自动探测本机 Python（`.env.local` → 虚拟环境 → 系统 `PATH` → `py -3` → Conda/Anaconda）。
   - 首次运行若缺少依赖，会优先从本地离线包 `v1/wheels/` 安装（覆盖 Windows x64 的 Python 3.10 ~ 3.13，无需外网）；若当前 Python 版本不在离线包内，则自动依次尝试清华、阿里云、腾讯云与 PyPI 官方源安装。后续更新 [`v1/requirements.txt`](file:///e:/chatbot/v1/requirements.txt) 后可运行 `python v1/download_wheels.py` 刷新离线包。
   - **首次运行绑定主人**：按终端提示输入你的大号 QQ 号，系统会生成本地强锁文件 `v1/data/master.lock`。
2. **打开角色工坊**：浏览器访问 `http://localhost:8080`（默认管理密码 `admin123`，建议登录后及时修改）。
   - 在面板中填入你的大模型 `API Key`（支持 DeepSeek、OpenAI 兼容接口或本地 Ollama），配置角色档案、台词语料、表情包与白名单。
3. **安全关闭**：双击根目录 [`一键关闭.bat`](file:///e:/chatbot/一键关闭.bat)，会安全释放端口 `8080` / `3001` 并关闭 NapCat，**不影响日常登录的主号 QQ**。

---

## 📖 更多文档
- 使用与功能说明：[`v1/README.md`](file:///e:/chatbot/v1/README.md)
- 架构设计与工程规范：[`docs/`](file:///e:/chatbot/docs/)

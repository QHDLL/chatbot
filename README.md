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
│   ├── data/             # 运行时数据（studio.db、chatbot.db、config.json、master.lock、uploads）
│   ├── main.py           # 启动主入口
│   ├── stop.py           # 安全终止脚本
│   ├── 一键启动.bat       # v1 目录快捷启动
│   └── 一键关闭.bat       # v1 目录快捷关闭
│
├── 一键启动.bat           # 根目录双击启动（自动拉起 NapCat + v1 后端）
├── 一键关闭.bat           # 根目录双击安全关闭
└── 启动NapCat.bat         # 单独拉起 NapCat
```

---

## 🚀 快速使用

- **开箱即用**：直接双击根目录 [`一键启动.bat`](file:///e:/chatbot/一键启动.bat)，脚本会自动探测本机 Python（虚拟环境 / 系统 PATH / `py -3` / Conda），缺失依赖时自动安装 `v1/requirements.txt`，并自动探测拉起 NapCat 与控制面板（默认 `http://localhost:8080`）。
- **自定义路径（可选）**：若本机 Python 或 NapCat 安装在非标准路径，可复制 [`.env.local.example`](file:///e:/chatbot/.env.local.example) 为 `.env.local` 并填写 `PYTHON_EXE` / `NAPCAT_BAT`（`.env.local` 已被 `.gitignore` 忽略，不会上传到仓库）。
- **安全关闭**：双击根目录 [`一键关闭.bat`](file:///e:/chatbot/一键关闭.bat)，安全清理机器人服务端（端口 8080）与 NapCat 进程，不影响日常主号 QQ。
- **详细文档**：参阅 [`v1/README.md`](file:///e:/chatbot/v1/README.md) 与 [`docs/`](file:///e:/chatbot/docs/) 目录。

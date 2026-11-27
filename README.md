# Sora 3.0

一个自建的、带**长期记忆**的 AI 伴侣。前后端全套开源，包括 Web 端、Android（Capacitor）壳、Chrome 侧边栏扩展。

> ⚠️ **本仓库只开源代码**。不提供托管服务、不提供任何形式的免费部署。如果想跑起来，你需要自己准备 VPS + 域名 + SSL 证书，按下面的步骤搭。

## 功能一览

- 💬 会话流式对话，支持多模态识图
- 🧠 长期记忆系统：向量检索 + 热度衰减 + 自动整合合并
- 📖 共读模式：并排读书 + 划线批注 + 页内讨论
- 📓 自动日记（日 / 周 / 月三档）
- 🎨 Artifact 画布：HTML/Markdown/代码文件版本化 + 隔离子域预览沙箱
- 🕰️ 会话内上下文窗口自适应压缩
- 📱 Capacitor Android App（复用同一份前端代码）
- 🧩 Chrome 侧边栏插件：一键读当前网页给 Sora

## 技术栈

- **后端**：Python 3.11+、FastAPI、PostgreSQL 16 + pgvector、SQLAlchemy 2、APScheduler
- **前端**：React 19、Vite、TypeScript
- **移动**：Capacitor 6（Android）
- **LLM**：默认走硅基流动 SiliconFlow（OpenAI 兼容接口），可自换任意 OpenAI 兼容供应商

## 目录结构

```
Sora-mem/
├─ backend/              后端 FastAPI 服务
│  ├─ app/               路由 / 模型 / 服务 / 调度器
│  ├─ scripts/           一次性迁移脚本
│  ├─ migrations/        Alembic 迁移
│  ├─ requirements.txt
│  └─ .env.example       环境变量样例（复制为 .env）
├─ frontend/             React + Vite 前端
│  ├─ src/
│  ├─ android/           Capacitor Android 工程
│  ├─ package.json
│  └─ .env.example       前端环境变量样例
├─ chrome-extension/     Chrome 侧边栏扩展
├─ deploy/               部署参考（自己按需改）
│  ├─ nginx/
│  └─ systemd/
├─ ops/                  运维脚本（健康检查 / 备份 / 恢复）
├─ dr/                   数据库 schema 参考
├─ LICENSE               MIT
└─ README.md
```

## 本地开发

### 后端

```bash
cd backend
python -m venv venv
source venv/bin/activate            # Windows: venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env                # 编辑 .env，至少填 DATABASE_URL / SECRET_KEY / DEEPSEEK_API_KEY

# 建库（本机 PostgreSQL 里）
createdb sora_db
psql sora_db -c "CREATE EXTENSION IF NOT EXISTS vector;"

# 建表 + 首个 admin 账户
PYTHONPATH=. python scripts/create_first_user.py

# 启动
PYTHONPATH=. uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

### 前端

```bash
cd frontend
npm install
cp .env.example .env.local          # 编辑，指向本地后端
npm run dev                         # http://localhost:5173
```

### Chrome 扩展

1. 编辑 `chrome-extension/sidepanel.js` 顶部的 `SORA_ORIGIN` 改成自己的 Sora 前端地址
2. 编辑 `chrome-extension/sidepanel.html` 里 iframe 的 `src`
3. Chrome → 扩展程序 → 打开开发者模式 → 加载已解压的扩展程序 → 选 `chrome-extension/` 目录

### Android App

```bash
cd frontend
npm run build
npx cap sync android
# Android Studio 打开 frontend/android/ 打 APK
```

## 生产部署（要点）

**这是提示，不是保姆教程。默认你已经会 nginx + systemd + PostgreSQL。**

1. **VPS**：Debian/Ubuntu，装好 Python 3.11+、Node 20+、PostgreSQL 16、pgvector、nginx、certbot
2. **域名 + SSL**：主域 `your-domain.com`，Artifact HTML 预览建议**独立子域** `sandbox.your-domain.com`（隔离脚本执行）
3. **改 `deploy/nginx/*` 里的 `your-domain.example`** 为你的域名，放到 `/etc/nginx/sites-available/`，certbot 签证书
4. **改 `deploy/systemd/*` 里的路径和域名**，放到 `/etc/systemd/system/`
5. **`backend/.env`**：`PUBLIC_BASE_URL=https://your-domain.com`、`CORS_ORIGINS=https://your-domain.com,capacitor://localhost`
6. **`frontend/.env.production`**：`VITE_API_BASE_URL=https://your-domain.com/api`、`VITE_ARTIFACT_SANDBOX_ORIGIN=https://sandbox.your-domain.com`

## 安全提醒

- **`.env` 已在 `.gitignore` 里，永远别提交真实密钥**
- 生产 `SECRET_KEY` 用 `openssl rand -hex 32` 生成
- Chrome 扩展、Android 网络白名单里的域名请务必改成你自己的
- Android 包名默认 `com.example.sora`，如果你想上架必须改成你拥有的域名反写

## License

MIT License，见 [LICENSE](LICENSE)。

## 说明

本项目是个人为自己搭的 AI 伴侣，代码里保留了一些"我"的口吻和 Sora 的人设默认值——你完全可以在设置里改。

# 协作方式

主系统由仓库维护者在 `main` 上开发。两位同事分别负责一个独立应用，通过 Fork 和 Pull Request 提交修改。公开仓库不添加 Collaborator，同事不能直接向本仓库的分支推送。

## 分支

| 角色 | 分支 | 目录 |
| --- | --- | --- |
| 仓库维护者 | 本仓库 `main` | `ai-bid-evaluation-system/` |
| 同事 A | 自己 Fork 中的 `feature/app-a` | `apps/app-a/` |
| 同事 B | 自己 Fork 中的 `feature/app-b` | `apps/app-b/` |

`main` 是主系统的正式开发主线。同事的 `feature/app-a` 和 `feature/app-b` 创建在各自 Fork 出来的仓库里，不是本仓库上的可推送分支。

## 提交步骤

1. 同事先 Fork 本仓库。
2. 在自己的 Fork 中创建开发分支：同事 A 使用 `feature/app-a`，同事 B 使用 `feature/app-b`。
3. 修改完成后，从自己的 Fork 向本仓库的 `main` 提交 Pull Request。
4. 仓库维护者审核、处理冲突，并决定是否合并到 `main`。
5. 未经审核，不修改主系统核心模块，包括 `ai-bid-evaluation-system/backend/` 和 `ai-bid-evaluation-system/frontend/` 中的现有接口、页面、数据库迁移和依赖锁定文件。
6. 不提交真实业务数据、数据库文件、密码、Token、API Key、内网地址、上传文件和运行产物。
7. 同事优先只改自己的 `apps/app-a/` 或 `apps/app-b/`。
8. 如果必须修改主系统公共接口，在 Pull Request 中先说明原因、调用方和兼容性影响，等审核同意后再合并。

## 应用边界

每个应用独立运行，并提供浏览器可访问的 Web 页面。语言和框架由负责该应用的同事选择。

应用使用自己的数据存储、上传目录、运行产物和配置。主系统的 MySQL 业务库、上传目录和运行产物目录不作为这两个应用的默认存储。

iframe 的页面要求、自适应布局、授权来源和 Cookie、跨域、上传下载说明见根目录 `README.md` 的「iframe 接入规范」。两个应用的端口、服务名、启动方式和正式部署位置尚未确定，不在文档或代码中先行规定。

## 依赖与配置

主系统 Python 依赖保持 `ai-bid-evaluation-system/backend/requirements.txt` 的现有锁定版本。安装命令：

```bash
pip install -r ai-bid-evaluation-system/backend/requirements.txt
```

前端在 `ai-bid-evaluation-system/frontend` 执行 `npm ci`。

本地配置从 `ai-bid-evaluation-system/backend/.env.example` 复制为本机 `.env`。`.env` 不进入 Git。

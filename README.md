# AI辅助评标系统

面向招投标文件的评标辅助系统。主系统提供项目、文件、解析、检索、评分和报告。另外两位同事各自在独立目录中开发 Web 应用，以后由主系统页面通过 iframe 嵌入。

## 功能介绍

主系统在浏览器中提供这些能力：

- 创建评标项目，上传招标文件和投标文件。
- 解析 PDF、Word 等文档，提取正文、表格和章节结构。
- 从招标文件提取评分项和评分标准。
- 对文档切片做向量检索，再用 Reranker 定位评分证据。
- 由大模型给出辅助评分，并导出 Excel 评分表和 Word 评标报告。

页面流程为：上传文件、文档解析、大纲确认、生成切片、证据检索、AI 评分、报告导出。

模型服务地址和密钥写在本机不被 Git 跟踪的 `.env` 中。仓库模板里的地址和密钥为空。

## 技术栈

| 部分 | 版本与框架 |
| --- | --- |
| 语言与接口 | Python 3.11、FastAPI |
| 数据 | MySQL、SQLAlchemy、PyMySQL |
| 页面 | Vue 3、Vue Router、Element Plus、Vite |
| 前端运行环境 | Node.js 20 |

前端建议使用已经验证过的 Node.js 20。本次验证使用的是 Node.js 20.19.0。

Python 依赖以 `ai-bid-evaluation-system/backend/requirements.txt` 为准。该文件锁定 159 个版本，已在 Python 3.11.18、macOS arm64 上从公开 PyPI 安装成功。保持这些版本，不升级、不删减、不替换。

## 目录

```text
.
├── README.md
├── CONTRIBUTING.md
├── apps/
│   ├── app-a/          同事 A 的独立应用，目前只有说明
│   └── app-b/          同事 B 的独立应用，目前只有说明
└── ai-bid-evaluation-system/
    ├── backend/        FastAPI 主系统
    └── frontend/       Vue 主系统
```

## 安装依赖

使用 Python 3.11。在仓库根目录执行：

```bash
pip install -r ai-bid-evaluation-system/backend/requirements.txt
```

这条命令对应主系统后端目录中的 `requirements.txt`。首次安装包含 Torch、MinerU 及其相关包，下载体积较大，安装时间较长。

`cbor`、`pylatexenc`、`warc3-wet-clueweb09` 在公开 PyPI 上是源码包。Windows 上安装这些包时可能需要本机 C 编译工具。`uvloop` 的环境标记会在 Windows 上跳过该包。本次完整安装验证是在 macOS arm64 上完成的。

前端在主系统前端目录安装锁定依赖：

```bash
cd ai-bid-evaluation-system/frontend
npm ci
```

`package-lock.json` 中的包地址来自 `https://registry.npmjs.org/`。同一目录中的 `npm run build` 已用 Node.js 20.19.0 验证可以通过。`package.json` 里的 `dev`、`build`、`preview` 脚本保持原样。

`test:nav` 和 `test:preview-window` 是前端单元测试，文件在 `ai-bid-evaluation-system/frontend/scripts/`。它们只检查工作台页签路由和附件预览路径，使用虚构的数字编号，不连接数据库、模型服务或业务文件。在已执行 `npm ci` 的前端目录中运行：

```bash
npm run test:nav
npm run test:preview-window
```

这两条命令不参与 `npm ci` 和 `npm run build`。本次在 Node.js 20.19.0 上，两条测试和 `npm run build` 均已通过。

## 本地配置

主系统的配置模板是：

`ai-bid-evaluation-system/backend/.env.example`

在该后端目录复制模板：

```bash
cd ai-bid-evaluation-system/backend
cp .env.example .env
```

真实的数据库密码、模型地址和 API Key 只写在本机 `.env`。`.env` 被根目录 `.gitignore` 排除，不进入 Git。同目录还有 `.env.development.example` 和 `.env.production.example`，同样只作为空模板。

日常修改主系统和运行完整评标，使用的都是上面这一份锁定依赖。完整评标还需要在本机 `.env` 填写自己的模型、向量、重排和文档解析服务。模型权重、上传文件、数据库和解析结果放在运行环境中，不放入仓库。

## 两位同事的应用

- 同事 A 使用 `apps/app-a/`。
- 同事 B 使用 `apps/app-b/`。
- 编程语言和 Web 框架各自选择，两个应用可以不同。
- 每个应用单独运行，并提供浏览器可以打开的页面。
- 数据存储、上传目录、运行产物和配置都使用该应用自己的位置，不使用主系统的 MySQL 业务库、上传目录或运行产物目录。
- 主系统现有目录、接口、数据库表结构和依赖版本保持不变。需要改公共接口时，在 Pull Request 中说明原因和兼容性影响。

协作流程见 `CONTRIBUTING.md`。

## iframe 接入规范

以下规范适用于 `apps/app-a/` 和 `apps/app-b/`。主系统目前还没有嵌入代码。两个应用的端口、服务名、启动方式和正式部署位置都尚未确定，文档不规定这些值。

1. 应用提供 Web 页面，页面能在浏览器中直接打开。只提供命令行程序不符合接入要求。
2. 页面使用自适应布局，宽度跟随 iframe，内容在较窄宽度下仍可阅读和操作。
3. 页面能够被主系统以 iframe 嵌入。嵌入页面不依赖只能由用户手动打开的新窗口才能完成主要操作。
4. 嵌入安全策略允许经过授权的主系统来源。使用 `Content-Security-Policy` 的 `frame-ancestors` 列出这些来源。若同时设置 `X-Frame-Options`，取值为允许该授权来源的策略，而不是要求去掉全部点击劫持防护，也不使用 `frame-ancestors *`。授权来源放在该应用自己的环境配置中。本地开发可以沿用主系统模板里的本机页面来源；生产来源在部署环境配置，不写进公开源码。
5. 应用使用自己的数据存储和配置文件。配置模板可以提交，填好的配置不提交。
6. 公开源码不写死真实生产 URL、内网地址、账号和密钥。页面地址、接口地址和允许嵌入的来源都从该应用的环境配置读取。
7. 需要登录、Cookie、跨域请求、上传或下载时，在该应用的说明和 Pull Request 中单独写明兼容性要求：
   - 登录态若放在 Cookie 中，说明 `SameSite`、`Secure` 以及 iframe 作为第三方上下文时浏览器是否会拦截。
   - 应用接口与主系统页面不同源时，跨域允许的来源从环境配置读取，并说明是否需要携带 Cookie。
   - 上传和下载说明文件是否必须由顶层页面发起。iframe 内无法完成时，写明替代方式。
8. 在端口、服务名、启动方式和部署位置确定之前，Pull Request 只说明本机临时验证方式，不把未确定的值写成项目约定。

## 仓库内容

当前仓库只包含程序源码和配置模板。不包含模型密钥、填好的生产配置、数据库、上传文件、解析结果、向量库、评标结果和其他业务数据。

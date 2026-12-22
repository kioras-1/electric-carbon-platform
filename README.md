# 电碳知识图谱与决策融合平台

本仓库交付 `outlook_bsns/ec_merged` 最终版本，包含前后端源码、模型资源、示例输入与启动脚本。v1.0.1 修复了新版 Werkzeug 密码格式的识别问题：新注册及修改密码后可正常登录。其余业务代码按原文件复制。界面设计提案、旧版备份和开发虚拟环境不属于部署内容。

## 获取完整部署文件

**服务器部署请下载 [Releases 中的完整部署包](https://github.com/kioras-1/electric-carbon-platform/releases/latest)**，文件名为 `electric-carbon-platform-full.zip`。解压后目录就是运行根目录。

GitHub 页面自带的 `Source code.zip` 和 `git clone` 只包含源码及较小资源；部分模型和中文模型安装包因体积较大，仅随完整部署包交付。缺失文件及 SHA-256 见 `LARGE_FILES.json`；全部原始交付文件的校验信息见 `SOURCE_MANIFEST.json`。完整包无需另外下载本项目的 BERT、BGE ONNX、调度及预测权重；Python 库与可选 Ollama 模型仍需安装。

## 目录

| 路径 | 用途 |
| --- | --- |
| `ec/server/app.py` | Flask 后端入口，同时提供前端页面 |
| `ec/client/` | 前端 HTML、JavaScript、CSS、图标与专利展示资源 |
| `ec/server/knowledge_graph/` | 文档抽取、表格/公式关系抽取及统一图谱 |
| `ec/server/dispatch*` | 低碳发电调度模块及固定模型 |
| `ec/server/factor*` | 时空碳排放因子模块、固定模型与参考资源 |
| `data/` | 随项目提供的三套测试输入，属于示例资料 |
| `wheels/` | spaCy 中文模型离线安装包（完整部署包内） |
| `requirements.txt` | 原项目依赖声明 |
| `DEPENDENCIES-observed.txt` | 交付时本机环境的包版本记录，用于排错参考 |

## Python 环境与安装

本次交付验证环境为 **Windows / Python 3.11**；建议服务器使用 Python 3.11。Linux 原生部署步骤如下，Linux 环境和整套依赖重新安装未在本次交付中实测。

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r requirements.txt
python -m pip install --no-deps wheels/zh_core_web_sm-3.8.0-py3-none-any.whl
```

Windows 可使用原有 `一键安装依赖.bat`，或使用 `.venv\Scripts\activate` 激活环境后执行上述 pip 命令。不要复制开发机 `.venv` 到服务器。依赖声明使用版本范围，未来安装结果可能变化；`DEPENDENCIES-observed.txt` 是环境记录，包含平台差异，不应直接作为跨平台安装清单。

## 配置与首次管理员

复制 `ec/config/app-config.json.example` 为同目录的 `app-config.json`。该模板采用 18109 端口；`storage` 留空，程序会自动使用自身目录下的 `ec/server/data` 和 uploads。避免填写开发机绝对路径。

启动前设置独立的 `JWT_SECRET` 环境变量，例如 Linux：

```bash
export JWT_SECRET="$(python -c 'import secrets; print(secrets.token_hex(32))')"
```

生产服务中应由服务器管理员固定保存这个值，所有工作进程使用相同值。不要直接使用模板占位密钥。

公开交付不包含开发机的用户、密码、上传资料、图谱草稿及计算历史。首次部署请在**启动服务前**运行以下命令，交互设置一个自己的管理员账号（密码不会写入命令历史）：

```bash
python bootstrap_admin.py
```

该脚本只初始化部署账号文件，不改变应用代码；已有账号文件时会拒绝覆盖。启动后可用该账号登录并审核新注册用户。

## 启动与服务器接入

```bash
cd ec/server
python app.py
```

默认访问 `http://服务器IP:18109/`，接口状态可检查 `http://127.0.0.1:18109/api/`。Windows 也可双击原有 `启动电碳融合系统.bat`。

可通过 `SERVER_HOST`、`SERVER_PORT` 覆盖监听地址及端口，通过 `DATA_DIR` 设置业务数据目录。迁移上传目录前请核对相应模块的存储配置；最简单的方式是保留默认目录并整体持久化。数据、模型及上传目录需要相应读写权限。服务器可由 systemd 等服务管理器管理上述进程，前置 Nginx 提供域名和 HTTPS，并允许长时间计算请求。上传上限在当前后端中为 16 MiB，反向代理的限制也应匹配。

仓库保留的旧 `ec/Dockerfile`、Compose 和 shell 脚本来自此前版本，其依赖安装与端口配置不完全对应本次 18109 入口，**本次未验证，部署以本 README 的 Python 入口为准**。

## 可选外部服务

- **Neo4j**：配置模板默认关闭投影；SQLite 为本地业务存储。如需 Neo4j 图谱投影，由管理员配置服务地址、账号与密码后启用。
- **Ollama**：用于语言模型细化、扫描件及图片视觉处理。按需安装 Ollama 并准备 `qwen2.5:7b`、`qwen2.5vl:7b`；未安装时相应模型增强能力不可用，不能视为完整视觉抽取环境。
- **外部预测接口**：`/api/predict` 代理接口通过 `prediction` 配置外部服务。随项目内置的发电量预测权重与这个外部代理接口分别配置。

## 运行数据与验证范围

启动后业务数据库、账号及任务历史由程序在运行目录生成；停止服务后整体备份 `ec/server/data`、实际上传目录及服务器配置。`factor_resources` 中保留的是算法依赖的冻结参考/仿真资料，不能当作真实业务测量数据，不能随意删除或替换。

交付检查结果见 `DELIVERY_CHECKS.md`。本次只做交付文件完整性和隔离启动检查，不宣称重新验收全部业务流程或已完成服务器生产部署。

本仓库未额外授予项目开源许可证；附带第三方库、模型及资源仍适用各自原有许可证和使用条件。

# 交付检查

- API status /api/: 200
- /: 200
- /dashboard.html: 200
- /entity-extract.html: 200
- /kg-builder.html: 200
- /low-carbon-dispatch.html: 200
- /spatiotemporal-carbon-factor.html: 200
- /generation-forecast.html: 200
- New deployment administrator login: passed
- Repeated bootstrap refuses to overwrite users.json: passed
- All copied original files match SHA-256 manifest: passed
- Development accounts, runtime databases, uploads, local configuration absent: passed

以上检查在 Windows / Python 3.11 与原开发环境依赖下完成，使用交付副本和隔离空数据目录。未重新安装依赖，未验收 Linux、Docker、外部 Ollama/Neo4j 或全部业务计算流程。隔离测试账号及日志未包含在公开交付包。v1.0.1 修复 app.py 两处密码格式识别；新增 bootstrap_admin.py 仅用于首次部署账号初始化。

修正版增加验证：7 项平台回归全部通过；实际 840 行示例预测输出 24 步；调度模型及因子模型资源检查通过。原始发布包经 GitHub 重新下载，SHA-256 与 CRC 均通过，发现账号兼容性问题后修复。

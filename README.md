# 屏幕监控

在 Windows 上记录前台应用活动，自动跳过空闲时段，并提供应用统计、活动时间轴、提醒规则和报告。采集数据保存在本机 SQLite 数据库中。

## 安装与运行

需要 Python 3.11 或更新版本。在项目目录中运行：

```powershell
python -m pip install ".[desktop]"
screen-monitor init --config .\config.yaml
screen-monitor gui --config .\config.yaml
```

只使用 CLI 时，运行 `python -m pip install .`。使用 `screen-monitor --help` 查看后台采集、状态、统计和导出命令。

配置文件决定数据库、日志与报告的位置。DeepSeek 报告是可选功能。启用后，生成的活动摘要会发送给配置中的服务商。项目包含不带凭据的默认配置。

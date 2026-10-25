# Linux server hardening skill

面向无人值守 Linux 主机的诊断与恢复技能。入口是 [SKILL.md](SKILL.md)。

- 保留提供的故障恢复原文，并注明硬件案例与证据边界。
- 可选关闭自动休眠，分别覆盖系统层与 GNOME / KDE 桌面策略。
- 只读检测当前 Wi-Fi、附近缓存接入点和网卡的 6 GHz 能力；发现实际环境时建议切到 5 GHz 做稳定性对照。

使用支持 `SKILL.md` 的技能管理器添加本仓库，或将 `SKILL.md`、`references/`、`scripts/` 放入名为 `linux-server-hardening` 的技能目录。加载技能不会自动修改主机配置。

独立运行无线检查（Python 3，无第三方 Python 依赖）：

```bash
python3 scripts/check_wifi_environment.py
```

验证：

```bash
python3 -m unittest discover -v -s tests
```

检测器不扫描、不切换连接，也不输出 SSID、BSSID 或凭据。没有工具、权限或缓存时会保留未知状态。

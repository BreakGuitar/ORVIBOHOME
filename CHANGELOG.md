# 变更记录

## 1.0.0 — 2026-11-29

首个正式版本，基于 v0.9.1 做代码规整与发布准备。仓库采用源码平铺结构：集成源码位于仓库根目录，`custom_components/orvibo_home/` 由用户安装时在 HA 配置目录中创建；移除 `hacs.json`，不支持 HACS 自动安装。

### 命名与链接

- HA 显示名统一为 `ORVIBO HOME`，集成域名保持 `orvibo_home`，codeowner 为 `@Breakguitar`。
- 文档与问题反馈链接统一为 `https://github.com/breakguitar/orvibohome` 与 `/issues`。
- 在 `__init__.py`、`config_flow.py`、`www/orvibo-door-lock-card.js` 入口处添加上游来源署名备注；保留上游 MIT 许可证。

### 代码规整

- 移除未使用的导入与死代码：未注册的浴霸 climate 实体、未注册的普通 switch 实体、未使用的能力查询辅助函数、未使用的工具函数。
- 统一陈旧云端快照的灯状态判定：与 `parsers/light.py` 一致，按 value1 优先（亮度仅兜底），不再单独用 `brightness > 0` 推断开关。
- 清理注释中的房间名、设备名和历史版本号；运行时判定仍完全依赖协议字段，不含场景或账号硬编码。
- 证书改为运行时解析：优先读取 `<HA 配置目录>/orvibo_home_certs/`，兼容旧版随包 `certs/`；仓库不再包含私钥。

### 验证

- `tests/verify.py` 共 418 项检查全部通过，新增发布检查：显示名、版本、作者、链接、署名备注、证书剔除、旧显示名清除、无房间硬编码。
- 全量 Python 语法编译通过；导入审计仅保留包级 `__all__` 再导出。

### 历史沿革

v0.6.2 → v0.9.1 共 30 个迭代版本，完成域名与显示名统一、设备识别覆盖 232 台、父子归集、属性体系、灯状态与浴霸 7 模式、临时诊断实体清理等工作。完整逐版明细见上游工作文档，本仓库只保留当前版本的正式记录。

## 0.9.1 — 2026-11-29

- 按方案 B 删除 336 个临时诊断实体，保留 224 个传输路径实体；实体总数由 776 降至 440。
- 单设备诊断显示名通过产品名索引回填，统一 type38/type503 同型号灯的显示。

## 0.9.0 — 2026-11-29

- MixPad 固件版本取 `settings.mixpadVersion.sysVersion`；`gwVersion` 仅作网关固件字段。
- 同 pid 的 type38 与 type503 灯统一显示名，控制协议保持各自原有路径。

## 0.8.9 — 2026-11-29

- 灯开关状态改为 value1 优先（0=开，1=关），亮度仅兜底；修复关灯后仍显示开的问题。
- 浴霸移除 climate 入口，由 select 提供 7 个真实业务模式，智能恒温由 switch + number 承担。

## 0.8.2 — 2026-11-29

- 域名 `orvibo_haos_bridge` → `orvibo_home`；codeowner → `@Breakguitar`；显示名改为 `Orvibo Home`。

# ORVIBO HOME

Home Assistant 自定义集成，用于接入欧瑞博（ORVIBO / 智家365 / HomeMate）家庭设备。

- 版本：**1.0.4**（2026-12-12）
- 集成域名：`orvibo_home`
- HA 显示名：`ORVIBO HOME`
- 许可证：MIT（见 [LICENSE](LICENSE)）

本项目由 [mozzie1121/orvibohomebridge](https://github.com/mozzie1121/orvibohomebridge) 修改而来，保留上游署名与 MIT 许可证条款。详见 [NOTICE.md](NOTICE.md)。

## 功能

- 云端 `readtable` 全量设备发现 + SSL 长连接状态推送 + 可选局域网网关直连。
- 通用设备分类与父子关系推导：按 `deviceType/subType/extAddr/parentId` 等协议字段判定，不按房间名、设备名、账号或家庭硬编码；同名设备、任意账号/家庭均可直接使用。
- 实体平台：`light`、`switch`、`cover`、`climate`、`fan`、`camera`、`select`、`number`、`button`、`sensor`、`binary_sensor`、`event`。
- 属性读取：亮度、色温、缓亮/缓灭、通电状态、硬件/软件版本、门锁状态与电量、浴霸运行模式等。
- 控制：灯（开关/亮度/色温）、窗帘、空调/地暖、新风、晾衣架、智能浴霸（7 模式 + 智能恒温开关 + 温度滑块）、MixSwitch 全开/全关按钮。
- 门锁：事件截图/录像、历史记录、用户名称映射、临时密码下发/撤销/查询。
- 无线场景开关：按云端 `remoteBind` 拓扑生成「按键1」…「按键6」按钮代理，可复现按键原有绑定（单灯开/关/取反、场景全开/全关）；同时提供「按键事件」实体与 `orvibo_home_scene_key_event` 总线事件，可自行接到自动化。
- 诊断：设备传输路径（LAN / 云端 / 双通道）、设备原始状态与设置导出、按键绑定拓扑（`scene_bindings` / `scene_key_bindings`）与按键样本帧。

## 无线场景开关的按键

电池版无线场景开关（`deviceType=132`）在 Home Assistant 里会有两类实体：

| 实体 | 作用 |
| --- | --- |
| `button.…_按键1` … `button.…_按键6` | 点按等同按下面板上的实体键，按云端绑定关系下发（只有配置了绑定的键才会生成动作） |
| `event.…_按键事件` | 记录最近一次按键事件（`press` / `single_press` / `double_press` / `long_press`），状态属性含按键号与绑定目标 |

按键绑定以云端 `remoteBind` 为准：设备目标做开/关/取反，场景目标按成员表批量下发。设备增删按键绑定后需重载集成，按钮才会按新拓扑重建。

事件总线用法示例：

```yaml
trigger:
  - platform: event
    event_type: orvibo_home_scene_key_event
    event_data:
      key_no: 3
action:
  - service: light.toggle
    target:
      entity_id: light.study_lamp
```

按键动作在后台执行（场景批量下发可能耗时数秒），按钮点击会立即返回；同一按键 1 秒内重复点击会被去抖，动作未结束时再点会记作「最后一击」，结束后补跑一次。

## 安装

### HACS（自定义仓库）

1. HACS → 集成 → 右上角菜单 → 自定义仓库。
2. 类型选 **Integration**，地址填写 `https://github.com/breakguitar/orvibohome`。
3. 搜索 `ORVIBO HOME` 并安装，重启 Home Assistant。

### 手动安装

将仓库中的 `custom_components/orvibo_home/` 整个目录复制到 HA 配置目录下的 `custom_components/orvibo_home/`，然后重启 Home Assistant。

## 证书配置（新安装必读）

集成与云端建立双向 TLS 连接。**本仓库不包含任何证书或私钥**，需要自行放置三个 PEM 文件：

| 文件 | 用途 |
| --- | --- |
| `client_cert.pem` | 客户端证书 |
| `client_key.pem` | 客户端私钥 |
| `server_ca.pem` | 服务端 CA 证书 |

放置位置（优先）：

```text
<Home Assistant 配置目录>/orvibo_home_certs/
    ├── client_cert.pem
    ├── client_key.pem
    └── server_ca.pem
```

兼容说明：旧版本曾将证书放在 `custom_components/orvibo_home/certs/`。如果升级前该目录已有证书，无需改动，集成会自动沿用它；但**不要**把私钥提交到任何公开仓库。

这些文件是官方 App 与云端通信使用的通用协议凭证，不属于你的账号密码，也不包含家庭隐私数据；请按官方 App 所在环境自行提取与保管。文件权限建议设为仅 HA 运行用户可读。缺少证书时，集成会在日志中提示上述目录与文件名。

## 添加集成

1. 设置 → 设备与服务 → 添加集成。
2. 搜索 `ORVIBO HOME`（或域名 `orvibo_home`）。
3. 输入智家365 / HomeMate 账号（手机号或邮箱）与密码。
4. 选择家庭，再选择需要接入的设备。
5. 可在集成选项中调整：设备选择、区域分组、传输模式（自动 / 仅 LAN / 仅云端）、云端轮询间隔、MixPad 独立 LAN 凭据、门锁用户名称映射。

## 服务

| 服务 | 说明 |
| --- | --- |
| `orvibo_home.set_lock_user_name` | 设置门锁用户 ID 的显示名称 |
| `orvibo_home.fetch_video` | 拉取门锁事件录像并转为 MP4 |
| `orvibo_home.list_events` | 查询门锁事件历史 |
| `orvibo_home.cleanup_history` | 清理过期截图/录像 |
| `orvibo_home.grant_temp_password` | 下发临时密码 |
| `orvibo_home.revoke_temp_password` | 删除临时密码 |
| `orvibo_home.list_temp_passwords` | 查询临时密码元数据 |
| `orvibo_home.dump_devices` | 导出云端设备原始数据到 `config/www/orvibo_export/` |

## 验证

不依赖 Home Assistant 运行时的静态/逻辑验证脚本：

```bash
python tests/verify.py
```

全部检查通过会输出 `ALL CHECKS PASSED`。

## 常见问题

- **找不到集成**：确认目录结构为 `custom_components/orvibo_home/manifest.json`，重启 HA 并清除浏览器缓存。
- **日志提示找不到证书**：按「证书配置」章节放置三个 PEM 文件后重启 HA。
- **设备显示离线**：云端 `deviceStatus` 记录可能长时间不刷新；集成按设备类型使用不同的可信窗口，并可由 LAN 推送纠正。
- **灯开关状态与亮度不一致**：灯的开/关以协议开关位为准，亮度在关灯后仍可能保留；这是设备真实行为，不是错误。
- **浴霸模式与 App 不一致**：浴霸的 7 个业务模式由 `select` 实体提供，`climate` 实体只用于空调/地暖。
- **点「按键N」灯不动**：先确认该键在 App 里确实有绑定（诊断导出的 `scene_bindings` 可查），再看日志是否有「按键 N 复现绑定动作」。若动作已下发但灯没响应，多为局域网网关排队或超时，可在选项里改用「自动 / 仅云端」传输模式对照。
- **按键事件实体一直没状态**：物理按键的上报帧尚未确认，本版本按键事件依赖设备上报显式 `keyNo`；未识别时只能用按钮代理，诊断里的 `scene_key_packets` 会保留样本帧便于核对。

## 目录结构

```text
.
├── custom_components/orvibo_home/   # Home Assistant 集成本体
├── tests/verify.py                  # 本地验证脚本
├── CHANGELOG.md                     # 版本变更记录
├── NOTICE.md                        # 上游来源与署名
├── SECURITY.md                      # 安全与证书说明
├── hacs.json                        # HACS 仓库元数据
└── LICENSE                          # MIT 许可证
```

## 致谢与声明

此插件在 mozzie1121/orvibohomebridge 的插件上修改而来，若有冒犯请告知，将立即删除。原链接 https://github.com/mozzie1121/orvibohomebridge

本项目仅供学习与家庭自动化使用，与欧瑞博官方无关。使用前请确认你所在地区及账号的使用条款允许此类接入。

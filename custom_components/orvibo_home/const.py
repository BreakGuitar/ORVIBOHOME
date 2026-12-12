from datetime import timedelta

# 双向 TLS 证书不随仓库分发：运行时优先读取 HA 配置目录下的
# orvibo_home_certs/，旧版本中放在集成目录 certs/ 的证书继续兼容。
CERT_DIR_NAME = "orvibo_home_certs"
CLIENT_CERT_FILE = "client_cert.pem"
CLIENT_KEY_FILE = "client_key.pem"
SERVER_CA_FILE = "server_ca.pem"

DEFAULT_POLL_INTERVAL_MINUTES = 30
MIN_POLL_INTERVAL_MINUTES = 5
MAX_POLL_INTERVAL_MINUTES = 1440
UPDATE_INTERVAL = timedelta(minutes=DEFAULT_POLL_INTERVAL_MINUTES)
SSL_MAX_RECONNECT_ATTEMPTS = 3

# 云端 deviceStatus 记录的可信窗口：超过该时长未更新的 online/值字段视为陈旧，
# 不据此覆盖运行状态（LAN 通道推送的设备云端记录可能长期不刷新，
# 用陈旧快照覆盖会把"实际已关"的设备显示成"开"）。
CLOUD_RECORD_STALE_SECONDS = 7200

# cloud_only 休眠设备（门锁 522 / 晾衣机 52）的云端记录可信窗口。
# 这类 WiFi 直连设备不走 LAN 网关，休眠/节能期 deviceStatus.online 常报 0，
# 且记录只在刷卡/开门等操作时更新——数天不刷新是常态，不能用 2 小时通用阈值
# 判离线（早期版本门锁全部实体 unavailable 即此因）。放宽到 7 天：有云端记录且
# 在窗口内即视为可达，超过 7 天彻底无记录才判离线。
CLOUD_ONLY_ONLINE_WINDOW_SECONDS = 7 * 86400

# 智能浴霸（type=520/sub=456）的 thermostat.runMode 协议值 ←→ 中文模式映射。
# 来源：真机 App 逐项点动日志（statusType=520/sub=456），
# 业务模式的协议字符串均已实测确证，不保留"待验证"状态。
#   fan=吹风  bath=沐浴  dry=干燥  air=换气  warmer=取暖  smart=智能恒温  off=关
# 照明为独立子设备（501/428，走 onoff.status），不占用 runMode，单独建灯实体。
BATH_HEATER_MODE_OFF = "关闭"
BATH_HEATER_SMART_MODE = "智能恒温"
BATH_HEATER_MODE_TO_RUNMODE = {
    "照明": "light",  # 仅展示占位，照明实际走独立灯实体，绝不下发 runMode=light
    "取暖": "warmer",
    "换气": "air",
    "吹风": "fan",
    "干燥": "dry",
    "沐浴": "bath",
    "智能恒温": "smart",
    BATH_HEATER_MODE_OFF: "off",  # select 统一提供关闭入口
}
BATH_HEATER_RUNMODE_TO_MODE = {v: k for k, v in BATH_HEATER_MODE_TO_RUNMODE.items()}
BATH_HEATER_RUNMODE_TO_MODE["light"] = "照明"  # 仅反查展示，绝不下发

# select 实体统一提供全部 7 个主机模式（含智能恒温与关闭）。
# 照明是独立灯实体，不放入 select；climate 的 HVACMode 无法表达这些业务模式。
BATH_HEATER_SELECT_MODES = (
    "取暖", "换气", "吹风", "干燥", "沐浴", BATH_HEATER_SMART_MODE, BATH_HEATER_MODE_OFF,
)

# 智能浴霸（type=520）真实业务功能清单，来源：欧瑞博智能浴霸 C1 官方说明书。
# 照明为独立子设备（501/428），单独建灯实体，故主机模式清单不含照明。
BATH_HEATER_REAL_MODES = (
    "照明", "取暖", "换气", "吹风", "干燥", "沐浴", "智能恒温",
)
BATH_HEATER_HOST_MODES = (
    "取暖", "换气", "吹风", "干燥", "沐浴", "智能恒温",
)

CMD_HELLO = 0
CMD_LOGIN = 2
CMD_CONTROL = 15
CMD_STATE_UPDATE = 42
CMD_HEARTBEAT = 32
CMD_HANDSHAKE = 6
CMD_GET_FAMILY = 201
CMD_GET_DEVICE_LIST = 263
CMD_CLOTHES_HORSE_CONTROL = 98
CMD_CLOTHES_HORSE_STATE = 99
CMD_CLOTHES_HORSE_QUERY = 100
CMD_COS_AUTH = 313  # Skill.GetCOSAuthorization：换取门锁媒体（图片/视频）COS 凭证
CMD_TEMP_PASSWORD = 246  # 下发临时密码（type/effectTime/number/phone）
CMD_DELETE_AUTHORIZATION = 247  # 删除授权（uid/deviceId/authorizedId）

SOFTWARE_NAME = "ZhiJia365"
SOFTWARE_VERSION = "50103309"
SYS_VERSION = "Android14_34"
HARDWARE_VERSION = "Google Pixel 8"
LANGUAGE = "zh"
PHONE_NAME = "Pixel 8"
SOFTWARE_VER = "5.1.3.309"
DEBUG_INFO = "Android_ZhiJia365_34_5.1.3.309"

DOMAIN = "orvibo_home"
MANUFACTURER = "ORVIBO"

# HA 事件总线：门锁状态/事件（解锁、门铃、锁状态、门状态）
LOCK_EVENT = "orvibo_home_lock_event"
TEMP_PASSWORD_EVENT = "orvibo_home_temp_password_event"
# 无线场景开关按键事件（按键被按下 → 驱动 HA 自动化）
SCENE_KEY_EVENT = "orvibo_home_scene_key_event"
# dispatcher 信号前缀：实体按 f"{SCENE_KEY_SIGNAL}_{device_id}" 订阅
SCENE_KEY_SIGNAL = "orvibo_home_scene_key_signal"

# 场景成员批量下发的并发上限。真机日志：一次 12 台全并发把 LAN 网关请求队列
# 打满，12 条控制全部 GatewayRequestTimeoutError，随后网关心跳也超时，
# 整批回退云端耗时 16s。限制并发后完成即补位。
# 实测（2026-12-12 10:07，11 台）单条 LAN 响应 p50 0.46s / p90 2.60s /
# 最大 2.96s，其中只有 3 台在 0.4s 内返回、8 台要 2~3s：说明瓶颈是这些成员
# 本身的链路耗时，而不是在飞数量。并发压到 4 只是把它们排队，11 台批量从
# 不限流的 2.7s 变成 2.0~5.6s 且单条延迟毫无改善，故一度回调到 6。
#
# 2026-12-12 10:41 实测（LAN 通道，37 条 cmd=15）推翻"并发能提吞吐"：
# 网关回包本身是串行的，逐条节奏约 185ms（单条 RTT 0.17s，6 条并发时
# 批次里最后一条要等 1.57s）。11 台 6 并发总耗时 1.88s，串行推算 2.1s，
# 差别可以忽略——并发只是把排队从客户端搬到网关内部，代价是单条等待变长
# （占 4.5s 超时的 35%）。故收敛到 4：总耗时基本不变，单条等待压到
# ~0.74s，同时给"突发十几台"留出上限。过载保护仍由批间冷却负责。
SCENE_MEMBER_CONCURRENCY = 4

# 场景批次冷却：真机日志证明压垮网关的不是"一批 11~12 台并发"，而是上一批
# 刚结束（间隔 0s）就立刻发下一批——第一批 11 台 2.7s 全部成功，2.7s 后
# 第二批 12 台全部 request_timeout 并连带网关心跳失败。两批之间留一个短冷却
# 比继续压低并发更贴近真实瓶颈。
SCENE_BATCH_COOLDOWN_SECONDS = 1.0

# LAN 单条控制请求超时。实测正常 LAN 响应最小 0.10s / 中位 0.46s /
# p90 2.60s / 最大 2.96s（41 条样本，8 条 >2s）。原 8.0s 会让一次点按卡满
# 8 秒才开始回退云端；而 3.0s 的余量只有 45ms，慢一点就会误判超时并重复
# 回退云端下发，故取 4.5s：既覆盖实测最慢值，又比 8s 缩短近一半回退延迟。
LAN_CONTROL_TIMEOUT = 4.5

# 本地按键代理去抖窗口：抑制按钮无反馈期间的连点造成场景任务堆积。
LOCAL_KEY_DEBOUNCE_SECONDS = 1.0

# 本地按键 toggle 的"已下发意图"有效期：按键取反优先读目标设备的明确状态，
# 但状态要靠 cmd=42 回填（实测 0.17~0.7s，最长可达数秒）。反馈没回来前再按
# 一次会读到旧状态、重发同一条指令（表现为"点了没反应"）。故本地下发后记下
# 目标状态，在该窗口内且比最后一次推送更新时以意图为准。
KEY_INTENT_TTL_SECONDS = 10.0

# 登录后下行探活超时：真机 2026-12-12 10:37 会话登录成功，但随后 2 分 16 秒
# 内 0 条云端推送、两次心跳全超时（疑似云端把旧会话粘住）。登录成功后立刻
# 发一次 cmd=32 等回包，失败即断开重连，把"云端瞎着"的时间窗从 ~4 分钟
# （两个心跳周期）压到几秒。实测正常回包近乎瞬时，5s 足够。
SSL_DOWNLINK_PROBE_TIMEOUT = 5.0

HTTPS_HOST = "china.orvibo.com"
# 国际区集群（ORVIBO HOME 海外用户，数据与中国区独立分区）
HTTPS_HOST_GLOBAL = "homemate.orvibo.com"
SSL_HOST_GLOBAL = "homemate.orvibo.com"
HTTP_HEADERS = {
    "Content-Type": "application/json; charset=utf-8",
    "User-Agent": "okhttp/3.12.8",
}
SIGN_KEY = "nQ45RjPtOws96jmH"

SSL_HOST = "china.orvibo.com"
SSL_PORT = 10002
DEFAULT_KEY = "khggd54865SNJHGF"
MAGIC = bytes([0x68, 0x64])
ID_UNSET = b'\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20\x20'

DEVICE_TYPE_COVER = "cover"
DEVICE_TYPE_SWITCH = "switch"
DEVICE_TYPE_LIGHT = "light"
DEVICE_TYPE_CLOTHES_HORSE = "clothes_horse"
DEVICE_TYPE_SENSOR = "sensor"
DEVICE_TYPE_CLIMATE = "climate"
DEVICE_TYPE_FAN = "fan"

# HA 平台路由映射（device_type_raw → HA 平台字符串）
# 注意：隐藏类别（114/135/136/137/143/518/14/150/511）不在本表，由
# device_types.HIDDEN_CATEGORIES 在 coordinator 层过滤。
from .device_types import DEVICE_PROFILES, _CLASS_ID_MAP as _TYPE_CLASS_ID_MAP  # noqa: E402


def _platform_to_device_type(platforms) -> str:
    """按声明的平台集合选出兼容的旧版 device_type 字符串。"""
    if "light" in platforms:
        return DEVICE_TYPE_LIGHT
    if "switch" in platforms:
        return DEVICE_TYPE_SWITCH
    if "cover" in platforms:
        return DEVICE_TYPE_COVER
    if "climate" in platforms:
        return DEVICE_TYPE_CLIMATE
    if "fan" in platforms:
        return DEVICE_TYPE_FAN
    if {"sensor", "binary_sensor", "camera"} & set(platforms):
        return DEVICE_TYPE_SENSOR
    return "unknown"


DEVICE_TYPE_MAP = {
    device_type: _platform_to_device_type(rule.platforms)
    for device_type, rule in DEVICE_PROFILES.items()
}
# 历史兼容：type=300 是共享类型（地暖 / 温湿度 / 门锁），按 subType 细分；
# type=52 晾衣机是多能力设备，保留独立 device_type 字符串。
DEVICE_TYPE_MAP[300] = DEVICE_TYPE_SENSOR
DEVICE_TYPE_MAP[52] = DEVICE_TYPE_CLOTHES_HORSE

_CATEGORY_PLATFORM = {
    rule.category: _platform_to_device_type(rule.platforms)
    for rule in DEVICE_PROFILES.values()
}
CLASS_ID_MAP = {
    class_id: _CATEGORY_PLATFORM.get(category, DEVICE_TYPE_SENSOR)
    for class_id, category in _TYPE_CLASS_ID_MAP.items()
}

CONF_USERNAME = "username"
CONF_PASSWORD = "password"
CONF_PASSWORD_HASH = "password_hash"
CONF_CLOUD_REGION = "cloud_region"
CONF_FAMILY_ID = "family_id"
CONF_LOCK_USER_NAMES = "lock_user_names"  # {user_id: 名称}，持久化于 entry.options
CONF_TRANSPORT_MODE = "transport_mode"  # auto / lan_only / cloud_only
CONF_USE_INDEPENDENT_LAN_CREDENTIALS = "use_independent_lan_credentials"
CONF_LAN_USERNAME = "lan_username"
CONF_LAN_PASSWORD = "lan_password"
CONF_LAN_PASSWORD_HASH = "lan_password_hash"
CONF_POLL_INTERVAL_MINUTES = "poll_interval_minutes"
# 设备区域归类方式：room=沿用智家365房间（默认）；family=按设备大类
# （MixPad 中控面板 / MixSwitch 面板）归类。手动指定的区域永远优先。
CONF_AREA_GROUPING = "area_grouping"
AREA_GROUPING_ROOM = "room"
AREA_GROUPING_FAMILY = "family"
CONF_AVAILABILITY_NOTIFICATIONS = "availability_notifications"
CONF_NOTIFY_ONLINE = "notify_online"
CONF_NOTIFY_OFFLINE = "notify_offline"
CONF_NOTIFY_SERVICE = "notify_service"
CONF_UPDATE_CHECK_ENABLED = "update_check_enabled"
CONF_UPDATE_CHECK_INTERVAL_HOURS = "update_check_interval_hours"
DEFAULT_UPDATE_CHECK_INTERVAL_HOURS = 24
MIN_UPDATE_CHECK_INTERVAL_HOURS = 6
MAX_UPDATE_CHECK_INTERVAL_HOURS = 168

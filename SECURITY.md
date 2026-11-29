# 安全说明

## 证书与私钥

本仓库**不包含**双向 TLS 证书或私钥。运行集成需要三个 PEM 文件：

- `client_cert.pem`
- `client_key.pem`
- `server_ca.pem`

请将其放在 Home Assistant 配置目录下的 `orvibo_home_certs/`。这些文件是从官方 App 环境中提取的通用协议凭证，不属于你的账号密码，但仍是私钥材料，请勿提交到 Git 仓库、聊天工具或公开网盘。旧版本随集成分发的 `certs/` 目录仍被兼容，但不应继续使用该方式分发私钥。

## 凭据存储

集成只保存账号的密码摘要（32 位大写 MD5）与会话信息到 Home Assistant 配置条目，不保存明文密码。诊断导出会对 token、sessionKey、手机号等敏感字段脱敏；`dump_devices` 服务会导出原始数据，请仅在受信任环境使用并妥善保管导出文件。

## 漏洞反馈

如发现安全问题，请通过 GitHub Issues 反馈，或先联系维护者再公开细节。涉及账号凭据或私钥的信息请勿贴在公开 issue 中。

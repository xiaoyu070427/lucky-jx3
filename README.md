# 开心大侠 · 剑网三工具箱

一个基于 Python + PySide6 的《剑侠情缘网络版叁》（剑网三）桌面辅助工具箱。纯本地数据优先，聚合游戏本地数据、茗伊插件数据与多个公开接口，提供角色配装、属性计算、奇遇、资历榜、战绩、硬件监控、自动弹奏等功能。

> 本项目为非官方玩家工具，与西山居、金山软件无任何关联。请勿用于任何违反游戏用户协议的行为。


## 下载

最新版请到 [Releases](https://github.com/xiaoyu070427/lucky-jx3/releases/latest) 下载 `lucky-jx3.exe`，单文件免安装，双击即用。当前版本 **v1.11**，Windows 10/11 x64。

## 功能一览

- **角色配装**：读取游戏本地数据 / 茗伊插件，展示装备详情、套装计数、附魔与五行石，配装模拟器（`jcl_calc.py`）。
- **属性计算**：心法属性、装备评分、套装效果。
- **奇遇查询**：触发时间、社区公开流水。
- **战绩 / 资历榜**：JJC 单场详情、推栏资历榜（含周升降）。
- **硬件监控**：任务栏实时显示 CPU / GPU / 内存 / 网卡，基于 PDH / NVML / ctypes。
- **自动弹奏**：MIDI 乐谱 → 按键序列（可加载 DD 驱动）。
- **帧率工具**：基于 36002 帧间隔内存的帧率调整。
- **问题反馈、自动更新**：可选的反馈服务与 GitHub 更新通道。

## 目录结构

```
.
├── jx3_keymover.py       # 主程序（PySide6 单窗口）
├── jcl_calc.py           # 配装 / 属性计算核心
├── jx3_updater.py        # 自动更新
├── jx3box_api.py         # 魔盒 API（token 仅存本地）
├── mingyi_*.py           # 茗伊本地数据解析（金钱 / 奇遇）
├── tuilan_rank.py / jjc_rank.py  # 推栏榜单 / JJC
├── piano_tool.py         # 自动弹奏
├── hwmon.py / fps_tool.py        # 硬件监控 / 帧率
├── pendant_*.py / qiyu_time_community.py  # 挂件 / 奇遇社区流水
├── feedback_mail.py      # 问题反馈（可选）
├── jcl_data/             # 运行数据（图标、装备库、空模板配置）
├── icons/ sect_bg/ school_*/ ...  # 图片素材
├── build_slim.py         # PyInstaller 精简打包脚本
└── requirements.txt
```

## 运行环境

- **操作系统**：Windows 10 / 11（硬件监控、自动弹奏、帧率工具依赖 Windows API）。
- **Python**：3.10+（开发用 3.13）。
- **依赖**：见 `requirements.txt`。

```bash
pip install -r requirements.txt
python jx3_keymover.py
```

打包为单文件 exe：

```bash
pip install pyinstaller
python build_slim.py
```

## 密钥与隐私配置（重要）

开源版**不内置任何 API 密钥或账号凭据**。涉及联网/密钥的功能需自行配置：

| 功能 | 配置方式 |
|---|---|
| 百度 OCR（科举识别联网通道） | 在程序设置页填入自己的百度 OCR API Key / Secret Key；不填则默认走「本机 OCR」通道（Windows.Media.Ocr，不联网、不耗额度） |
| 推栏资历榜 / 陌生人角色档 | 设置环境变量 `JX3_TUILAN_SIGN_KEY`（签名密钥，两处共用），并在 `jcl_data/tuilan_headers.json` 填自己的抓包 token / deviceid |
| 问题反馈 | 在 `jcl_data/feedback_config.json` 填自己的 `endpoint` 与 `token`；留空则禁用 |
| 魔盒 token | 程序内登录后仅保存在本机 `%APPDATA%\JX3KeyMover\`，不上传 |

`jcl_data/tuilan_headers.json`、`feedback_config.json`、`role_money_snapshot.json` 目前是**已清空的空模板**，请填入你自己的数据。**切勿把填了真实 token / 手机号 / 个人信息的配置文件提交到 Git。**

## v1.11 更新

- 在线装备详情改为游戏同款完整版：装备名按品质取色（橙武金光 / 紫 / 蓝 / 绿 / 白 / 红），属性/评分按魔盒配装器公式计算，补齐五彩石、大小附魔、特效原文。
- 套装改为固定 5 部位显示（冠、衣、腰带、护腕、鞋），已穿黄 / 未穿灰，`[2]/[4]` 为激活档位；相邻品级同 setId 可混搭累计。
- 修复魔盒数据晚到导致详情只显示半截的问题（跨线程信号改为 object 传递）。
- 更新后文件名为 `开心大侠v1.11.exe`。

## v1.10 更新

- 配装属性按魔盒分 DPS / 奶 / T 三套并移除破招；心法从武器推荐心法反推；门派编号按茗伊 ownerforce 实测校正。
- 属性简称 / Shift 提示 / 快照时间 / 配装码 stone 修复；社区补时间按角色一次查询并兼容区服别名。
- 修复从主页点角色进来顶上在线、右侧显示本机其他角色的串号 bug。

## v1.9 更新

- 修复非标准安装路径用户读不到茗伊数据 / 配装选不了角色：改用设置里定位保存的客户端路径，硬编码路径仅作兜底。
- 名片弹窗本地角色列表同步修复；JX3API 令牌只在手动刷新时消耗额度，填令牌不再自动补查。
- 任务栏监控首次打开即显示数据；Qt 原生右键菜单 / 文件对话框改中文。
- 修复测试服串服：快照 / 配装 / 金钱按当前服读取对应客户端，不再串回正式服。
- **设置迁移支持跨服**：来源与目标面板各自选「正式服 / 测试服」，可把正式服角色的设置迁到测试服（或反过来），选择重开后仍保留。
- 在线更新后统一文件名为 `开心大侠v1.9.exe`。

## 数据来源

- 游戏本地 SQLite / Lua 数据表、茗伊插件数据（本地优先）。
- 魔盒（jx3box.com）、推栏（pvp.xoyo.com）、JX3API、社区公开流水等公开接口。

## 免责声明

- 本项目仅供个人学习与研究使用，非官方软件。
- 使用第三方接口所产生的一切后果由使用者自行承担。
- 请遵守《剑侠情缘网络版叁》用户协议；由此产生的账号风险与本项目作者无关。

## 许可证

[MIT](LICENSE) © 2026 lucky jx3

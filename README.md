# 开心大侠 · lucky-jx3

剑网三（JX3）玩家工具箱，Python + PySide6 桌面程序，Windows 10/11 x64。当前版本 **v1.15**。

> 面向接手人的交接包：本目录就是**完整项目根目录**，`README.md` 在根，`python jx3_keymover.py` 可直接跑，`releases/` 是最终单文件 exe。
> 非官方玩家工具，与西山居/金山无关；请遵守游戏用户协议。

---

## 一、5 分钟上手

### 1. 运行环境
- Windows 10/11 x64（硬件监控、自动弹奏、帧率工具依赖 Windows API，其他功能跨平台无关紧要）
- Python 3.10+（开发机用 3.13），只需一个 pip 依赖：

```bash
pip install PySide6
```

### 2. 直接运行（源码模式）
```bash
cd lucky-jx3
python jx3_keymover.py
```
程序入口就是 `jx3_keymover.py` 的 `main()`。首次启动会建 `%APPDATA%\JX3KeyMover\` 配置目录。

### 3. 直接用现成 exe（不用装 Python）
`releases/开心大侠v1.15.exe`，双击即用，单文件免安装。
- SHA256：`c46faaa67c7e16b29757daa5114fa1bf0535d7d2fe1eaf84409d3cd48e210f20`
- 这是 v1.15 三轮体验修复后的最终版；更早的构建都已被它覆盖。

### 4. 自己打包
```bash
pip install pyinstaller
python build_slim.py
```
- 脚本：`build_slim.py` → 配置：`build_pyi_v13_slim_20261130/lucky-jx3-slim.spec`
- 产物名 `开心大侠v1.15.exe`（由 `build_slim.py` 的 `_EXE_NAME` 与 spec 的 `name=` 共同决定）
- **改版本时两处要同步**：`jx3_keymover.py` 的 `APP_VER`、`build_slim.py` 的 `_EXE_NAME`，外加 spec 的 `name=` 和 `version_info.txt`。
- 打包约 4~5 分钟；白名单里必须保留 `Qt6Qml.dll` + `QtQml.pyd` + `pyside6qml.abi3.dll`（`jcl_calc.py` 用 QJSEngine 算属性）。
- **根目录这 6 个数据文件是打包/运行必需，别删**：`icon.ico`（EXE 图标）、`icon_art.png`（任务栏图标）、`exam_bank.json`（科举题库 1591 条）、`qiyu_data.json` + `qiyu_detail.json`（奇遇数据）、`pzlib_seed.json`（离线角色库快照）。spec 的 `datas` 和 `icon=` 直接引用它们，缺一个 `python build_slim.py` 就报错，源码启动也会缺题库/奇遇/图标。

### 5. 自检
```bash
python jx3_keymover.py --selftest
```
基线是 **25 PASS / 1 FAIL**，FAIL 恒为 `[22] 推栏名片 AES` 样例断言，属历史遗留，别当回归。打包版可用 `JX3_SELFTEST_OUT=<文件> exe --selftest` 把结果落盘。

---

## 二、这程序干什么（功能地图）

| 功能 | 主要文件 | 数据来源 |
|---|---|---|
| 主窗口 / 页面调度 | `jx3_keymover.py` | — |
| 角色配装 / 属性计算 | `jcl_calc.py`、`game_attr_panel.py` | 游戏本地数据、魔盒配装器公式 |
| 茗伊数据解析 | `mingyi_money.py`、`mingyi_qiyu.py` | 客户端明文 `userdata.db`、茗伊 Lua 数据 |
| 配装模拟器界面 | `jcl_calc.py` | QJSEngine |
| 魔盒物品 / 秘境 / 挂件 | `jx3box_api.py`、`box_ids.py`、`dungeon_ledger.py`、`pendant_*.py` | 魔盒 `node.jx3box.com` |
| 推栏资历榜 / 名剑榜 | `tuilan_rank.py`、`jjc_rank.py` | 推栏 `pvp.xoyo.com` / `qdla` CDN |
| 战绩详情 / 最近比赛 | `jx3_keymover.py`（`JjcPersonDialog`）+ `jjc_rank.py` | 推栏 `/mine/match/*` |
| 奇遇社区流水 | `qiyu_time_community.py` | 社区公开接口 |
| 自动弹奏 | `piano_tool.py` | MIDI → 按键，可加载 DD 驱动 |
| 帧率工具 | `fps_tool.py` | 36002 帧间隔内存 |
| 硬件监控 / 任务栏条 | `hwmon.py` + `jx3_keymover.py` | PDH / NVML / ctypes |
| 问题反馈 / 自动更新 | `feedback_mail.py`、`jx3_updater.py` | 可选，需自行配置 |

界面只有两套皮肤：**ink 墨白 / noir 玄夜**，切换在设置页，配置键 `theme_mode`。

---

## 三、目录结构（打开就能看懂）

```
lucky-jx3/
├── README.md              ← 你正在看：上手 + 功能 + 目录 + 约定
├── jx3_keymover.py        ← 主程序入口（所有页面、worker、UI 都在这）
├── jcl_calc.py            ← 配装 / 属性计算核心
├── jjc_rank.py            ← 名剑榜与战绩接口封装（v1.15 新增）
├── tuilan_rank.py         ← 推栏资历榜封装
├── jx3box_api.py / box_ids.py / dungeon_ledger.py / ...   ← 其余业务模块
├── _diagcap.py            ← 崩溃诊断钩子（仅在环境变量 JX3_DIAGCAP 存在时 import）
├── build_slim.py          ← 打包脚本
├── requirements.txt       ← 唯一 pip 依赖：PySide6
├── build_pyi_v13_slim_20261130/   ← PyInstaller spec + 版本资源
├── */ 资源目录            ← icons / school_* / sect_bg / jcl_data / winrt ...
│   ├── jjc_medals/        ← 名剑榜金银铜牌（推栏官方六边形星级牌）
│   ├── rank_medals/       ← 资历榜前三奖牌（推栏官方无翅膀独立款）
│   └── force_icons/       ← 20 个官方门派角标（头像右下角用）
├── releases/
│   └── 开心大侠v1.15.exe  ← 最终交付产物
├── docs/
│   ├── 接手人须知.md      ← 避坑清单、数据流、调试模式
│   ├── 项目长期约定_原文.md  ← 历史沉淀的业务约定（含硬件/网络/凭据说明）
│   ├── 工作日志_2026-12-16.md ← v1.15 当天完整改动流水
│   ├── 构建日志_v115c.log
│   └── 自检日志_v115c.log
└── assets_reference/
    └── 门派图标/          ← 官方门派图标原始素材备份
```

---

## 四、接手前必读（最容易踩的坑）

1. **别为验证覆盖率批量查角色**：JX3API 每查一次都花钱，只查用户点名的角色，绝不为测试遍历。优先用缓存 / 假数据 / 本地快照。
2. **金币数据源**：读游戏客户端明文 `interface/my#data/<guid>@zhcn_hd/userdata/userdata.db` 的 `tAlertTodayVal`，不解密、不用内置快照。茗伊 `role_stat.jx3dat` 解不开，只做补缺。
3. **闪退三铁律**（v1.14 根治，别破）：① worker 结束后用 `self.sender()` + `_retire_slot()`，不 `deleteLater()`；② QThread 用 `_LIVE_QTHREADS` 持强引用；③ 退出走 `_wait_live_threads(5.0)` + `os._exit(rc)` 跳过 `Py_Finalize`。`main()` 入口**只有一句 `gc.disable()`**，别恢复定时器、别装 VEH。
4. **头像/榜单网络请求统一用 urllib + 模块级 opener**，别用 `QNetworkAccessManager`（打包版对 `qdla.pvp.xoyo.com` 静默失败）；每请求新建 opener 也别做。
5. **榜单规模**：推栏 `/mine/arena/top200` 一次返回 1000 条，榜单取数与渲染都是 1000；头像懒加载（滚到可见才请求），否则千行瞬间打爆线程池。
6. **凭据文件**：`jcl_data/tuilan_headers.json`、`feedback_config.json`、`role_money_snapshot.json` 在交接包里是**空模板/已移除**。真实 token 只存本机 `%APPDATA%\JX3KeyMover\`，别把填了真实凭据的文件提交到 Git。

详见 `docs/接手人须知.md` 与 `docs/项目长期约定_原文.md`。

---

## 五、当前状态（接手时点）

- 最终产物 v1.15 已打包、自检 exit 0（仅历史 AES FAIL）；**未提交 GitHub、未发布 Release**。
- v1.15 相比 v1.14 新增：名剑大会排行榜（1000 名、筛选、点行进战绩）、资历榜头像+门派角标、战绩全量翻页（20→224 场）、百工棋盘尺寸选择、多轮 UI 对齐与清晰度修复。完整流水见 `docs/工作日志_2026-12-16.md`。
- 真实官方素材来源链：MuMu 模拟器推栏 APK → `CodePush/codepush.zip` → `drawable-mdpi/`，详见 `docs/接手人须知.md`。
- 更多历史版本与设计取舍见 `docs/项目长期约定_原文.md`。

## 免责声明

仅供个人学习与研究，非官方软件。使用第三方接口产生的一切后果由使用者自行承担。
许可证 [MIT](LICENSE) © 2026 lucky jx3

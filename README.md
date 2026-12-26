# 开心大侠 · Lucky-JX3

剑网三（JX3）开源玩家桌面工具箱，基于 **Python + PySide6**，支持 Windows 10/11 x64。  
当前最新版本：**v2.0**

> 下载开箱即用单文件版本：[Latest Release](https://github.com/xiaoyu070427/lucky-jx3/releases/latest)  
> 非官方玩家工具，与西山居 / 金山无关；请遵守游戏用户协议。

---

## v2.0 核心功能

- **角色档案与茗伊快照**：自动扫描本机角色、配装属性模拟、任务与背包统计、多开 PID 角色联动识别。
- **记账小本全面升级**：
  - 支持 **商店购买**、**交易行确认购买**（OCR）、**副本拍团成交**（茗伊 `MSG_ROOM` 实时轮询）自动记账；
  - 自动关联 **系统收入 / 系统支出** 与差值补偿，支持延迟手动补记与整金抹零自动一对一防重复；
  - 游戏运行时轻提示「退游后同步」，退出游戏自动落盘刷新；
  - 支持记账页直接 **添加小号角色** 与自动切换、游戏内悬浮轻提示条 + 提示音。
- **江湖收藏**：隐元秘鉴（成就地图与系列合并卡）、奇遇信息、宠物大全（可选离线 OCR 扩展包）、名剑大会排行榜与战绩详情、秘境特殊。
- **实用工具**：
  - **科举答题**：题库秒查、一键自动答题、原创国风鎏金红圈视觉精准居中指示；
  - **自动弹奏**：MIDI 自动弹奏 + 内置 **44 首** 精选曲库，支持 DD 虚拟键鼠预热防弹开始菜单；
  - **百工秘试**（6×6 / 5×5 自适应识别）、硬件监控任务栏条、帧率工具等。
- **体验打磨**：左侧栏支持 **自定义分组与拖拽排序**、普通/门派/深浅皮肤 **秒切优化**、全新水墨启动动画与 Logo。

---

## 目录结构

```text
lucky-jx3/
├── lucky_jx3/        # 核心源码、UI 页面、资源与打包配置
├── docs/             # 使用说明、工作日志与技术文档
├── .gitignore
├── LICENSE
└── README.md
```

---

## 源码运行与打包

```bash
# 运行
cd lucky_jx3
pip install -r requirements.txt
python jx3_keymover.py

# 自检（基线 25 项全 PASS）
python jx3_keymover.py --selftest

# 打包单文件 exe（Windows）
pip install pyinstaller
python build_slim.py
```

---

## 隐私与安全说明

仓库已排除所有个人本地快照与会话凭据（`role_money_snapshot.json`、`tuilan_headers.json`、`equip_details.json`、`ticket.txt` 等），运行时真实配置与账本均仅保存在本机 `%APPDATA%\JX3KeyMover\`。  
离线宠物 OCR 模型包体积较大，独立托管于 [assets-pet-ocr Release](https://github.com/xiaoyu070427/lucky-jx3/releases/tag/assets-pet-ocr)。

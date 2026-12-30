# 三子棋机器人 · 文档导航

[项目首页](../README.md)　[自主对弈视频](https://harryren-ship-it.github.io/tic-tac-toe-robot/#autonomous)　[语音操控视频](https://harryren-ship-it.github.io/tic-tac-toe-robot/#voice)

## 从哪里开始

| 目标 | 建议顺序 |
| --- | --- |
| 了解系统如何工作 | [一局棋与模块分工](项目交接.md) → [架构与接口](系统架构与接口.md) → [项目需求](../PROJECT_GOALS.md) |
| 只在电脑上体验 | [运行指南](运行指南.md) → [视觉回放](视觉调试.md) → [接相机、人工代放](人工代放对弈.md) |
| 搭建机械臂 | [物料与加工图](../hardware/README.md) → [逐轴标定](HOME逐轴标定.md) → [取棋与九格示教](机械臂调试台.md) |
| 在台架上对弈 | [整机开局和异常恢复](整机对弈.md) → [助手与指定落子](智能助手.md) → [本地语音安装](../models/README.md) |
| 追溯实验过程 | [开发与验收](开发与验收.md) → [九格取放记录](历史/九格取放记录.jsonl) → [整机日志](历史/整机对弈示例.jsonl) |

## 维护说明

- 整机使用 [CAL4 9](../firmware/arm_controller/arm_controller.ino)。[当前点位](../config/arm.json)与[教室复调基准](../config/backups/arm_20261230_093916_pick.json)要一起保留。这套数据是在原台架上测的，换设备后需要重新标定。
- [实拍样本](../experiments/vision/)可直接用于离线测试。[图片](images/)与[演示视频](videos/)独立存放，方便查找。
- [历史看板](../验收看板.md)与[早期交付包](https://github.com/harryren-ship-it/tic-tac-toe-robot/releases/tag/v1.0.0-team)记录了调试过程和当时使用的版本。现在操作设备，请看上面的整机和助手指南。
- [赛题存档和参考仓库](参考资料.md)提供设计背景。

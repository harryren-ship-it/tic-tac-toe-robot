# Tic-Tac-Toe Robot · 视觉三子棋机械臂

> 浙江大学《运动控制与机器人》课程项目 · 复刻 2024 年电赛 E 题《三子棋游戏装置》
>
> 你落白棋，机械臂执黑应战。摄像头读盘，电脑算出下一手，机械臂吸起黑棋、落子、退回原位。只有摄像头确认九格都符合预期，这一手才算完成。

[▶ 自主对弈 · 45 秒](https://raw.githubusercontent.com/harryren-ship-it/tic-tac-toe-robot/main/docs/videos/autonomous.mp4)　 [▶ 语音操控 · 70 秒](https://raw.githubusercontent.com/harryren-ship-it/tic-tac-toe-robot/main/docs/videos/voice.mp4)　 [运行指南](docs/运行指南.md)　 [硬件与图纸](hardware/README.md)　 [全部文档](docs/README.md)

[![语音操控实拍，左侧为机械臂在中心格落子，右侧为助手显示的目标格 5](docs/images/voice.jpg)](https://raw.githubusercontent.com/harryren-ship-it/tic-tac-toe-robot/main/docs/videos/voice.mp4)

*点击画面查看语音演示。左侧是实机，右侧是同一时刻的上位机。*

## 实机演示

[![自主对弈末局，左侧实物黑棋连成一线，右侧为相机原图与校正后的九宫格](docs/images/autonomous.jpg)](https://raw.githubusercontent.com/harryren-ship-it/tic-tac-toe-robot/main/docs/videos/autonomous.mp4)

**自主对弈**　黑棋从中心 5 开局，占据 1、3 两角，最后补上 2，横向三连。实物上的连线在画面下方，校正图中对应最上面一行。可对照[同一走法的逐手记录](docs/项目交接.md)和[原始日志](docs/历史/整机对弈示例.jsonl)。

**语音操控**　先说“第一步下在 5 号”，核对金框后确认。白棋落在 6 号后，再指定黑棋落到 3 号。右侧棋盘会依次显示提议、执行和复核结果。

[下载自主对弈 MP4](docs/videos/autonomous.mp4?raw=1) · [下载语音操控 MP4](docs/videos/voice.mp4?raw=1)

## 系统架构

```mermaid
flowchart TD
    A[USB 摄像头] --> B[OpenCV 定位四角、校正、识别九格]
    B --> C[上位机核对棋局与回合]
    C -->|自主对弈| D[本地博弈选格]
    E[语音或文字] --> F[助手提出格号，用户确认]
    D --> G[核对目标格、全盘和机械臂状态]
    F --> G
    H[鼠标单击空格] --> G
    G -->|USB 串口| I[Arduino UNO R3]
    I --> J[PCA9685 四轴运动与电磁铁驱动]
    J --> K[固定点取棋、落子、回 HOME]
    K -->|新画面复核九格| A
```

这次复刻聚焦固定棋盘上的人机对弈。相机、底座和单个取棋点固定，玩家每轮补一枚黑棋。这样，视觉和机械臂只需约定 **1～9 号格**。镜头轻微偏移时可以重新找角，机械臂仍沿示教过的路径运动。移动底座或棋盘后需要重新标定。完整功能边界见[项目目标](PROJECT_GOALS.md)和[赛题出处](docs/参考资料.md)。

## 功能

| 模块 | 实现 |
| --- | --- |
| [视觉读盘](pc/vision.py) | 自动找角或手动选四角，透视校正到 360 × 360，逐格统计 HSV 颜色比例。遮挡或格线异常时拒绝输出不可靠的棋局。 |
| [对弈策略](pc/game.py) | 机器人执黑先行，首手随机选中心或四角。认真用 Minimax，普通优先取胜、其次防守，友好陪练随机选合法空格。 |
| [机械臂示教](docs/机械臂调试台.md) | 记录 HOME、取棋点和九格各自的高低位。移动时先抬升，再横移，最后下降吸放。 |
| [回合控制](pc/robot.py) | 新增白棋连续三帧一致并持续稳定 1 秒后再行动。回 HOME 后重新采集三帧，对比全部九格，稳定错盘时暂停。 |
| [智能助手](docs/智能助手.md) | SenseVoice 本地听写，DeepSeek 理解多轮对话、切换模式和解释棋局。文字或语音提议用 F8 确认，单击绿色空格直接授权。模型只能调用受限工具。 |

### 从斜拍画面到格号

![左侧原始画面标出菱形四角，右侧校正为九宫格，1 和 3 为黑棋，5 为白棋](docs/images/vision_auto_preview.png)

图中从下、左、上、右依次标出 **1、3、9、7**。把这四点映射到正方形的左上、右上、右下、左下，即可按行读取九格。图中结果为 `[1, 0, 1, 0, 2, 0, 0, 0, 0]`，其中 0 为空，1 为黑，2 为白。换镜头后要用角格检查方向，中心格在旋转后仍是 5。

## 快速运行

从 `main` 分支获取最新标定与两段演示。[早期团队交付包](https://github.com/harryren-ship-it/tic-tac-toe-robot/releases/tag/v1.0.0-team)保留当时的程序与标定，供版本回溯。

在 Windows 项目根目录运行以下命令。先用实拍样例试读棋盘，无需机械臂、摄像头或 API 密钥。

```bat
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -B -m pc.vision_ui
```

选择「实拍样例」，应当看到 **4 号白棋、5 号黑棋**。此处使用另一张实拍图。随后可以按手头的设备逐步联调。

| 设备 | 启动入口 | 验证目标 |
| --- | --- | --- |
| 仅电脑 | [启动视觉调试](启动视觉调试.cmd) | 打开样例，查看校正图与九格数组 |
| 电脑和摄像头 | [启动人机对弈](启动人机对弈.cmd) | 人工代放黑棋，验证读盘和博弈 |
| 完整台架 | [启动整机对弈](启动整机对弈.cmd) | 按[实机步骤](docs/整机对弈.md)核对 HOME 和空盘，F6 开局 |
| 完整台架与助手 | [启动智能助手](启动智能助手.cmd) | F9 切换窗口，点格或报格，按需[安装语音模块](models/README.md) |

**实机提醒**　仓库中的脉宽只适用于原台架。首次接线、移动或换装后，请先可靠支撑机械臂、断开动力，核对供电和关节行程，再逐点示教并空跑。相机只检查棋盘，无法判断手是否离开取棋区。自主模式请先补黑，再下白并撤手。

## 硬件与通信

- 720p USB 摄像头、四个启用的舵机通道、5 V 电磁铁与独立驱动模块。原台架使用 5 V / 15 A 电源，木板尺寸 420 × 297 mm。[物料表、棋盘模板及 34 孔加工图](hardware/README.md)
- 电脑通过 115200 波特率串口连接 Arduino UNO R3。整机固件握手为 `CAL4 9`。UNO 通过 I²C 控制 PCA9685，另用 D9 控制电磁铁驱动。运动完成回执和视觉复核分别判断“指令结束”与“棋子到位”。[接口与协议](docs/系统架构与接口.md)
- 整机使用固定 3 倍档，空手往返 3 倍，持棋横移 1.5 倍，升降与吸放保留原速。[固件源码](firmware/arm_controller/arm_controller.ino)

## 目录结构

```text
pc/                    Python 上位机、视觉、策略、助手与串口控制
firmware/arm_controller/  Arduino 整机固件
config/                示教点位、验收基准与视觉配置示例
hardware/              物料表、棋盘与底板加工文件
experiments/vision/    可离线回放的实拍样本
models/                本地语音模型安装工具
tests/                 规则、视觉、模拟控制器与界面测试
docs/                  操作指南、接口、验收记录、图片和视频
调试工具/               HOME 标定、点位示教、麦克风自检
```

## 开发环境与验证

开发机使用 Windows x64、Python 3.7、PyQt5、NumPy、OpenCV 和 Arduino UNO R3。依赖见 [requirements.txt](requirements.txt)。自主对弈和鼠标点格可离线运行。自然语言对话使用个人 OpenCode Go 凭据，在上位机本地配置。

```bat
.venv\Scripts\python.exe -B -m unittest discover -s tests
```

[自动化测试](tests/)覆盖规则、图像回放、模拟串口和交互异常。实机验证从单轴示教、九格取放、人工代放逐步推进到整机对弈，过程与复调结果见[开发与验收](docs/开发与验收.md)。

[文档导航](docs/README.md) · [项目交接](docs/项目交接.md) · [历史验收看板](验收看板.md) · [参考项目与赛题](docs/参考资料.md)

# 视觉三子棋机械臂

《运动控制与机器人》课程项目。机器人执黑先行，人类执白。电脑从俯拍画面识别九宫格，选定黑棋位置后，机械臂从固定取棋点吸取一枚棋子。每次回到 HOME，程序核对全部九格，确认落子正确才继续。

**第一次接手**　先看[项目架构与开发流程](docs/项目交接.md)，再按下面的步骤在电脑上回放。实物操作请读[整机对弈](docs/整机对弈.md)。当前整机使用 CAL4 9、四个关节、电磁铁和固定 3 倍档。

![验空后的点格界面，模拟控制器截图](docs/agent_click_board.png)

## 在 Windows 上运行

在解压后的项目根目录打开终端。开发机使用 Windows x64、Python 3.7.0、PyQt5 5.9.2、NumPy 1.21.6 和 OpenCV 4.10.0。其他 Python 版本需验证依赖与相机兼容性。

```bat
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -B -m unittest discover -s tests
.venv\Scripts\python.exe -B -m pc.vision_ui
```

点「实拍样例」，应看到黑 5、白 4。这里不需要相机、机械臂或 API 密钥。测试使用模拟串口和回放画面。使用虚拟环境时，下面各入口可将 `python` 换成 `.venv\Scripts\python.exe`。双击启动脚本会优先使用项目根目录的 `.venv`，没有时使用系统路径中的 Python。

| 想做什么 | 入口 | 操作说明 |
| --- | --- | --- |
| 识别棋盘、校正四角 | [启动视觉调试](启动视觉调试.cmd) · `python -B -m pc.vision_ui` | [视觉调试](docs/视觉调试.md) |
| 用相机下棋，人代放黑棋 | [启动人机对弈](启动人机对弈.cmd) · `python -B -m pc.vision_ui --play` | [人工代放](docs/人工代放对弈.md) |
| 连接相机与机械臂 | [启动整机对弈](启动整机对弈.cmd) · `python -B -m pc.robot_ui` | [实机流程](docs/整机对弈.md) |
| 用鼠标、文字或语音指定黑棋 | [启动智能助手](启动智能助手.cmd) · `python -B -m pc.robot_ui --agent` | [助手说明](docs/智能助手.md) |
| 复查 HOME、九格和取棋点 | [调试工具](调试工具/) | [四轴示教](docs/机械臂调试台.md) |

**同一时间只开一个占用设备的窗口。** 在整机页按 F9 即可切换助手。不要最小化整机主窗口，最小化会触发暂停。恢复后请重新指定落点，过期的黑棋提议不会重放。

## 实机和可选功能

- [物料与图纸](hardware/README.md)列出实购规格和最终加工文件。固件是 [arm_controller.ino](firmware/arm_controller/arm_controller.ino)，使用 Arduino UNO R3 与 Wire。
- [当前点位](config/arm.json)及[验收基准](config/backups/arm_20261226_151938_post_tune.json)必须同时保留。两者对应原台架。换装机械臂、移动底座或棋盘后，先重新示教和验证。上电前可靠支撑并核对 HOME，镜头无法检查手和 PICK。
- [视觉参数示例](config/vision.example.json)供查看。新电脑请在视觉调试页选择自己的相机、核对四角并保存，生成本机 `config/vision.json`。
- 本地博弈、单击选格和视觉回放不依赖云服务。文字对话需要个人 OpenCode Go 凭据，在助手的「密钥」中配置。请勿提交密钥。
- 语音输入按[语音安装说明](models/README.md)单独安装 SenseVoice。模型权重、开发机 DLL 和个人凭据均不随包分发。朗读使用 Windows 中文语音。

## 项目材料

[需求与边界](PROJECT_GOALS.md) · [系统接口](docs/系统架构与接口.md) · [验收看板](验收看板.md) · [开发记录](docs/开发与验收.md) · [参考项目](docs/参考资料.md)

历史记录包含旧固件、调速试验和旧版交互。当前操作以本页、整机说明和智能助手说明为准。

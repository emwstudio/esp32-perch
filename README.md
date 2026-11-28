# esp32-perch｜ESP32 鸟叫合成器

> 用一块微雪 ESP32-S3 开发板，实时合成 **2423 种鸟叫**。
> 不直接播放录音，而是根据鸟类鸣管物理模型生成声音，并配有完整中文界面。

[观看 Demo](#demo-演示) · [功能亮点](#功能亮点) · [工作原理](#工作原理) · [快速开始](#快速开始) · [构建与验证](#构建与验证)

## Demo 演示

[![esp32-perch 实机演示](docs/demo-poster.jpg)](docs/demo.mp4)

**[点击封面观看 Demo（约 14 秒，含声音）](docs/demo.mp4)**

视频展示了设备实时合成鸟叫、中文界面和触摸操作。演示声音来自设备实时合成，不是预置的鸟叫录音。

## 功能亮点

- **2423 种鸟类**：包含 12724 个音节和 2442 首鸣唱，全部鸟名已中文化。
- **群鸟合唱与单鸟模式**：开局自动轮换多种鸟类，也可以逐个选择想听的品种。
- **合唱 / 独奏**：单鸟位置支持四只鸟相互应答，或一只鸟连续鸣唱。
- **中文界面**：标题、鸟名、音量、模式、暂停及关机提示均为简体中文。
- **动态可视化**：星图轨迹随鸣叫包络变化，镜头跟随当前发声的鸟。
- **本地合成**：声音不依赖网络，设备中不存放鸟叫音频样本。
- **中文烧录页**：通过 Web Serial 安装固件，自动识别目标开发板。
- **自动关机**：暂停约 60 秒后关闭音频、屏幕和电源。

## 工作原理

Lyrebird 不是一台录音播放器，而是一台物理建模合成器。

1. 上游项目分析真实鸟叫，提取音高、时长、起音、声音强弱变化、颤音等参数。
2. 原始录音只用于分析，不作为音频样本打包进设备。
3. ESP32 使用 **Mindlin–Laje 鸟类鸣管振荡器**和音高跟踪声道模型，实时计算每一个音符。
4. 调度器按照不同鸟类的鸣叫序列组织合唱、应答和独奏，并为每只鸟加入细微的音高、节奏和响度差异。

设备中的 TF 卡用于存放**中文字体、许可证以及识别结果贴纸/资料缓存**，不用于存放鸟叫音频样本或 BirdNET 模型。

本项目移植自 [sha5b/M5Stack-Lyrebird](https://github.com/sha5b/M5Stack-Lyrebird)，
上游基线为 `9e213a6a8a26f7b67444b732f2d28b52a0f24a46`。本仓库针对
**Waveshare ESP32-S3-Touch-AMOLED-2.16** 重新适配显示、触摸、音频和电源驱动，
不包含 M5Stack Fire、CoreS3 或 M5Unified。

## 听声识鸟（方案 A）

新版采用分工方式：ESP32 录音、显示并播放 Lyrebird 合成音，MacBook 离线运行
BirdNET、匹配物种、转换贴纸并生成中文资料。ESP32 不运行完整 BirdNET，也不通过
Wi-Fi 传输音频。稳定版 [v1.0.0](https://github.com/emwstudio/esp32-perch/releases/tag/v1.0.0)
及其二进制不受此开发分支影响。

- BirdNET Analyzer 2.4，48 kHz / 16-bit / 单声道，每窗口 3 秒。
- 初始接受阈值 `0.65`，低置信度自动进入下一窗口，最多 5 个窗口（15 秒录音）。
- 结果页包含中文名、拉丁学名、命名者与年份、体长体重、记录月份、地区、
  224×224 贴纸、单鸟合成动画和可见来源署名。
- 有对应合成音时以固定 `0.5` 数字增益独奏；没有对应物种时不播放其他鸟替代。
- 录音、上传和推理期间静音；雷达页以 10 fps 扫描，中文只在内容变化时重绘。
- 资源下载失败、TF 读写失败、USB 上传失败和宿主超时分别显示，不静默消失。

### 准备 MacBook 主机环境

安装资源桥依赖：

```bash
python3.14 -m venv .venv
.venv/bin/python -m pip install \
  'birdnet==1.6.0' 'ai-edge-litert==2.4.1' \
  'onnxruntime==1.32.0' 'Pillow==11.3.0' 'platformio==6.2.0'
```

模型及标签的固定 SHA256 见 [听声识鸟协议与资源桥说明](docs/birdnet-protocol.md)。
首次准备模型、贴纸和资料需要网络；命中 TF 配对缓存后无需重复下载。

### 启动识别

先连接开发板的 `USB JTAG/serial debug unit` 端口，再在 MacBook 上运行：

```bash
BIRDNET_APP_DATA="$PWD/.superpowers/birdnet-cache/models" \
  .venv/bin/python tools/birdnet_bridge.py --listen --port /dev/cu.usbmodem3101
```

将麦克风靠近自然鸟声或测试音源，短按顶部最左侧 `IO18` 开始。识别中短按可中止并
重新开始；结果页短按只返回雷达，不会立即录音。TF 卡保存中文字体和按物种配对的
贴纸/资料缓存，不保存 BirdNET 模型，也不保存用于识别的鸟叫录音。

生成物种映射并运行主机检查：

```bash
python3 tools/generate_species_map.py
python3 tools/verify_species_map.py
.venv/bin/python tools/verify_birdnet_protocol.py
.venv/bin/python tools/verify_birdnet_bridge.py
.venv/bin/python tools/verify_app_birdnet.py
.venv/bin/python tools/verify_birdnet_ui.py
```

实机验证结果和识别限制见 [验证记录](docs/birdnet-validation.md)。

## 硬件

| 部件 | 型号 / 参数 |
| --- | --- |
| 主控 | ESP32-S3R8，240 MHz，8 MB 八线 PSRAM，16 MB 闪存 |
| 屏幕 | 2.16 英寸 CO5300 AMOLED，480 × 480，QSPI |
| 触摸 | CST9220 电容触摸，I²C |
| 音频 | ES8311 编解码器与扬声器功放，I²S / I²C |
| 电源 | AXP2101 电源管理 |
| 存储 | TF 卡，保存中文字体、许可证和按物种配对的贴纸/资料缓存 |

TF 使用 SPI2（SCK 2、MISO 3、MOSI 1、CS 41），AMOLED 使用 SPI3。

## 操作说明

以下触摸操作仅适用于稳定的 v1.0.0；听声识鸟版本改为 GPIO18 控制，固定 50% 音量，底部不显示按钮。

v1.0.0 屏幕底部从左到右是“上一只、模式、下一只”三个触摸区域：

| 区域 | 短按 | 长按 |
| --- | --- | --- |
| 上一只（A） | 上一个位置 | 每次降低 2% 音量 |
| 模式（B） | 单一鸟类时切换合唱 / 独奏 | 暂停 / 恢复 |
| 下一只（C） | 下一个位置 | 每次提高 2% 音量 |

共有 **2424 个循环位置**：

- 第 1 位是**群鸟合唱**：从 12 种鸟类中各选两只，定期轮换，约每分钟 34 首。
- 第 2–2424 位各对应一种鸟类，由四只鸟演唱。
- 群鸟合唱位置本身就是合唱，因此短按“模式”无效。

v1.0.0 的默认音量仍为 **0%**，试听时请长按“下一只”逐步提高音量；听声识鸟版本没有该调节入口。

暂停一分钟后，设备会关闭音频、屏幕并请求 AXP2101 关机。如果关机调用返回，
下一次触摸只唤醒屏幕，仍保持暂停；如果电源已经切断，下次冷启动会回到群鸟合唱。

## 快速开始

### 1. 获取项目

```bash
git clone https://github.com/emwstudio/esp32-perch.git
cd esp32-perch
```

### 2. 烧录固件

可以使用项目内的中文 Web Serial 页面：

```bash
cd web
npm install
npm run dev
```

在 Chrome、Edge 或 Opera 中打开终端给出的本地地址，按页面提示安装。

也可以用 esptool 直接烧录仓库中的合并镜像：

```bash
esptool.py --chip esp32s3 write_flash 0x0 \
  web/static/firmware/lyrebird-waveshare-amoled-2-16.bin
```

进入下载模式：**按住 BOOT，重新插拔 USB 或重新上电，然后松开 BOOT**。
选择 `USB JTAG/serial debug unit` 端口。正常使用设备时不要按住 BOOT。

### 3. 写入中文字体

字体和 OFL 许可证已随项目提供，无需读卡器，也不需要重新格式化 TF 卡。

先将 TF 卡插入开发板，把 `platformio.ini` 中的 `LYREBIRD_FONT_UPLOAD` 设为 `1`
并烧录，然后运行：

```bash
.venv/bin/python tools/push_font.py --port /dev/cu.usbmodem3101
```

工具会将 `assets/fonts/NotoSansSC.ttf` 和 `OFL.txt` 写入 TF 卡根目录，
并逐块及全文件校验 CRC32。看到两条 `verified` 后，将 `LYREBIRD_FONT_UPLOAD`
改回 `0`，再烧录正常固件。其他系统请替换为实际串口。

## 从源码构建

工具链固定为 pioarduino `55.03.311`（Arduino-ESP32 3.3.11 / IDF 5.5.5），
需要 Python 3.10–3.14；Node.js 20 或更新版本用于烧录网页。

已安装兼容版本的 PlatformIO 时：

```bash
pio run -e waveshare-amoled-2-16
pio run -e waveshare-amoled-2-16 -t upload
```

在 macOS 或 Linux 上使用项目内独立环境：

```bash
python3.14 -m venv .venv
.venv/bin/python -m pip install 'platformio==6.2.0'
.venv/bin/python -m pip install \
  'bitstring!=4.2.0,>=3.1.6' 'cryptography>=43.0.0' 'pyserial>=3.3' \
  'reedsolo<1.8,>=1.5.3' 'PyYAML>=5.1' intelhex 'rich_click<2' 'click<9'
.venv/bin/pio run -e waveshare-amoled-2-16
.venv/bin/pio run -e waveshare-amoled-2-16 -t upload
```

构建合并镜像和网页烧录清单：

```bash
./scripts/build-firmware.sh
```

## 构建与验证

```bash
python3 tools/verify_syrinx.py
python3 tools/verify_bird_names.py
python3 tools/verify_font_cache.py
python3 tools/verify_chinese_text.py
python3 tools/verify_ui_readouts.py
./scripts/build-firmware.sh

cd web
npm run check
npm run build
```

当前已验证：

- 全部 12724 个音节的合成器校验通过。
- 2423 个中文鸟名完整，名称与声音数据顺序一致。
- 中文字体缓存、标题排版、音量与 DSP 读数、按钮边框和触摸热区校验通过。
- 目标板的显示、触摸、实际鸟鸣、中文字体、CLI 刷写及 Web Serial 安装均已实测。
- 主机生成 454 × 232 星图预览，动画帧缓冲使用 210656 字节 PSRAM。

暂停静音、恢复爆音、电池供电和多指触控仍待专项验证，详见 [HANDOFF.md](HANDOFF.md)。

## 目录结构

```text
assets/                 字体、许可证、合成器校准数据
docs/                  Demo 视频、封面和星图预览
include/               鸟类、中文鸟名、显示、电源及板级配置
src/                   合成器、调度、中文界面、显示、触摸和音频驱动
tools/                 数据生成、字体写入、预览与验证工具
web/                   中文 Web Serial 烧录页
partitions.csv         应用分区
platformio.ini         目标板构建配置
```

主要模块：

- `src/syrinx.cpp`、`src/chorus.cpp`：鸣管合成器与鸣叫调度。
- `src/ui.cpp`、`src/chinese_text.cpp`：中文界面、字体宽度与抗锯齿渲染。
- `include/bird_names_zh.h`：与 `SPECIES` 顺序一致的 2423 个中文鸟名。
- `src/display.cpp`、`src/galaxy.cpp`：AMOLED 驱动与动态星图。
- `src/audio_es8311.cpp`：22.05 kHz 立体声 PCM 音频任务。
- `src/font_receiver.cpp`、`tools/push_font.py`：通过 USB 安全写入字体。

修改鸟类数据后，重新生成并检查中文鸟名：

```bash
python3 tools/generate_bird_names.py
python3 tools/verify_bird_names.py
```

生成星图预览：

```bash
python3 tools/preview_galaxy.py --out galaxy-preview
```

## 许可证与致谢

原项目：**[Lyrebird](https://github.com/sha5b/Lyrebird)**，
作者 **Shahab Nedaei · variable.gallery**。

本项目的移植和修改遵循原项目的 **CC BY-NC-SA 4.0（非商业使用）**许可证。
鸟类数据、原始录音来源及第三方依赖分别遵循各自许可证：

- 原始录音来自 xeno-canto 和 iNaturalist，本仓库不分发这些音频。
- 中文字体使用 Noto Sans SC，并附 OFL 许可证。
- 中文鸟名主要来自 IOC World Bird List 多语言名录（CC BY 3.0），
  辅以 AviList 编译数据（CC BY 4.0）及 12 条旧学名人工核对修正。
- ES8311 驱动保留 Apache-2.0 声明。
- Arduino_GFX、SensorLib 和 XPowersLib 保留各自上游许可证。

更详细的移植记录、验证数据和待办事项见 [HANDOFF.md](HANDOFF.md)。

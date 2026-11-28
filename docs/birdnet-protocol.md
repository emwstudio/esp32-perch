# 听声识鸟：宿主资源桥与 PBRD/1 协议

本文固定 MacBook 离线识别、资源缓存以及 USB 传输的当前契约。设备端录音、TF 事务和页面状态机在后续任务中实现；本文不把主机自测视为整板联调通过。

## 1. 职责与离线边界

- ESP32-S3 负责录音、显示、TF 缓存和 Lyrebird 合成音播放。
- MacBook 负责 BirdNET 推理、物种映射、贴纸下载转换和资料生成。
- BirdNET 推理不调用在线识别服务。首次准备模型、贴纸或资料时需要网络；已缓存的模型和资源可离线复用。
- 不下载完整贴纸仓库，只获取当前识别物种对应的资源。
- 找不到 Lyrebird 对应物种时，`speciesIndex=-1`，不得以其他鸟种代替。

## 2. 固定依赖与模型

主机环境使用 Python 3.14；依赖安装命令见 README。当前直接依赖为：

| 组件 | 固定版本 |
| --- | --- |
| `birdnet` Python 包 | `1.6.0` |
| BirdNET Analyzer 声学模型 | `2.4`，TF / FP32，LiteRT |
| `ai-edge-litert` | `2.4.1` |
| `onnxruntime` | `1.32.0` |
| `Pillow` | `11.3.0` |

BirdNET 包版本和分析器模型版本是两个不同编号，不能混用。

模型通过 `BIRDNET_APP_DATA` 指定到项目本地缓存，实际文件为：

```text
$BIRDNET_APP_DATA/acoustic-models/v2.4/tf/model-fp32.tflite
$BIRDNET_APP_DATA/acoustic-models/v2.4/tf/labels/en_us.txt
```

已下载文件的固定校验值：

| 文件 | 字节数 | SHA256 |
| --- | ---: | --- |
| `model-fp32.tflite` | 51726412 | `55f3e4055b1a13bfa9a2452731d0d34f6a02d6b775a334362665892794165e4c` |
| `labels/en_us.txt` | 259740 | `b50b77b7c3dfe40cd637e8cccdca0173a0a4ddee8867b830ff3c1a566f477f16` |

`recognize_pcm()` 使用 `birdnet.load("acoustic", "2.4", "tf", library="litert")`，`apply_sigmoid=True`、`sigmoid_sensitivity=1.0` 为推理默认值。每次输入只取 top-1；宿主桥返回该结果及其 sigmoid 置信度，应用层以 `0.65` 作为初始接受阈值。`--cache` 也只在大于等于该阈值时生成资源。

## 3. 音频输入

每个识别窗口严格为：

```text
48000 Hz × 3 秒 × 16-bit × 单声道 = 288000 字节
```

`recognize_pcm()` 拒绝其他字节数。WAV 自测输入要求 48 kHz、16-bit；立体声 WAV 只取左声道，交给推理的数据仍是 288000 字节单声道 PCM。设备 DMA 原始槽位数据不在这个主机接口直接传递，必须先由设备抽取成上述格式。

真实自测使用 BirdNET 官方 `soundscape.wav` 的前 3 秒，结果可复现为：

```json
{
  "scientific_name": "Poecile atricapillus",
  "english_name": "Black-capped Chickadee",
  "confidence": 0.8140558004379272,
  "species_index": 1,
  "map_version": "866c3d3012dc83f8322d26ae5b60df703be6c61af36744fe3564f42b536b98c3"
}
```

这只是主机离线推理自测，尚未证明 ES7210 实录音质或端到端识别准确率。

## 4. PBRD/1 帧

所有多字节整数均为小端序。头部由 Python `struct.Struct("<4sBBHIHHI")` 定义，固定 20 字节：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `magic` | 4 字节 | 固定 `PBRD` |
| `version` | `uint8` | 固定 `1` |
| `type` | `uint8` | 消息类型 |
| `flags` | `uint16` | 消息标志 |
| `transaction` | `uint32` | 一次录音、文件或查询事务 |
| `sequence` | `uint16` | 事务内块序号 |
| `reserved` | `uint16` | 保留，发送为 0 |
| `payloadLength` | `uint32` | payload 字节数，最大 65536 |

头部之后依次为 `payload[payloadLength]` 和 `crc32:uint32`。CRC 覆盖从 `magic` 到 payload 末尾，使用 CRC-32/ISO-HDLC（zlib 参数）。

其他边界：

- 路径不超过 128 字节，文本结果不超过 2048 字节。
- 初始数据块为 2048 字节。
- 错误 magic、版本、长度或 CRC 必须丢弃并重新同步，不得按未校验长度分配内存。
- 普通调试文本只能放入 `LOG` 帧，不能混入二进制流。

消息编号和方向：

| 值 | 名称 | 方向 |
| ---: | --- | --- |
| 1 | `REC_START` | 设备 → 宿主 |
| 2 | `REC_DATA` | 设备 → 宿主 |
| 3 | `REC_END` | 设备 → 宿主 |
| 4 | `FILE_BEGIN` | 宿主 → 设备 |
| 5 | `FILE_DATA` | 宿主 → 设备 |
| 6 | `FILE_END` | 宿主 → 设备 |
| 7 | `CACHE_QUERY` | 宿主 → 设备 |
| 8 | `RESULT` | 宿主 → 设备 |
| 9 | `ACK` | 双向，按消息集合校验 |
| 10 | `NACK` | 双向，按消息集合校验 |
| 11 | `ABORT` | 宿主 → 设备 |
| 12 | `LOG` | 双向，按消息集合校验 |

`ACK/NACK` payload 固定为 `struct.Struct("<BHIB")`：

```text
originalType:uint8
sequence:uint16
offset:uint32
error:uint8
```

`REC_END` 是独立的零 PCM 结束帧并携带整段 CRC；最后一个 `REC_DATA` 不兼任结束帧。`RESULT` 的契约包含有符号 `speciesIndex:int32`、`confidence:float32`、`mapVersion`、缓存状态和可选路径。无合成音、无贴纸和无补充资料必须分别表示。

设备实现采用停等重传：收到正确 ACK 才发送下一块；重复块不得重复追加，乱序块以 NACK 返回当前期望序号和已确认偏移。USB 断开、GPIO18 中止、宿主退出、超时和重连都必须结束旧事务，不能续写到新事务。

## 5. 物种映射

`assets/species-map.json` 由当前 `include/bird_data.h` 生成，包含 2423 个 0 基索引、来源提交和 SHA256。`mapVersion` 与映射 SHA256 相同：

```text
866c3d3012dc83f8322d26ae5b60df703be6c61af36744fe3564f42b536b98c3
```

规范化只处理大小写、下划线和空白；不自动处理 split/lump 或异名。固定回归项为 `Zosterops simplex → 114`（暗绿绣眼鸟）。`RESULT` 和 `meta.txt` 必须带同一 `mapVersion`，防止旧缓存把索引映射到错误鸟种。

## 6. TF 资源格式

设备只接受以下固定路径，安全学名由非 `[A-Za-z0-9_.-]` 字符替换为 `_` 得到：

```text
/birds/<Scientific_Name>/sticker.rgb565
/birds/<Scientific_Name>/meta.txt
```

贴纸严格为 224×224、RGB565、小端序，`100352` 字节。图片采用 Lanczos 等比缩放，透明区域合成到黑色背景。

`meta.txt` 每行一个 UTF-8 `key=value`，包括：

- 契约：`formatVersion=1`、`mapVersion`、`speciesIndex`、`stickerCrc`。
- 名称：`zh`、`en`、`scientific`、`authority`。
- 资料：`length`、`mass`、`months`、`places`、`recordCutoff`、`recordBasis`。
- 来源：`sourceSnapshot`、`capturedAt`、`stickerCredit`、`dataCredit`、`sourceCredit`。

缺失资料统一为 `暂无资料`。体长与体重独立缺失；未知 Lyrebird 映射时 `speciesIndex=-1`。

缓存写入必须先写贴纸并重新读取校验 CRC，最后提交带该 CRC 的 meta。读取时同时验证格式版本、映射版本和配对 CRC，不能混用新旧贴纸与资料。`CACHE_QUERY` 命中后跳过重复传输。

## 7. 资料快照与许可

贴纸和物种数据固定到 `alchaincyf/huashu-bird-sticker` 提交：

```text
fb4463b12e2d93c7dfc4335a1fc92203fb9173df
```

读取该快照的 `data/stickers.json` 与 `data/species.json`，不使用浮动的 `main`。贴纸署名与资料署名分开保存。

已核对的 Bird Album 页面提供插图 CC BY 4.0 信息，并在页脚标明 eBird 经 GBIF、CC BY 4.0 及 AVONET 数据来源。只有页面同时出现 GBIF 来源和明确 CC BY 4.0 条款时，桥接器才写入月份、地区、记录截止日期和 `dataCredit`；否则这些字段降级为 `暂无资料`。`recordBasis` 始终保留“记录多不代表鸟更多”的含义。

暗绿绣眼鸟真实缓存回归结果：

```text
zh=暗绿绣眼鸟
scientific=Zosterops simplex
authority=Swinhoe, 1861
speciesIndex=114
length=约11厘米
mass=约11克
months=4月、10–12月记录最多（北半球）
places=中国、美国、新加坡记录较多
recordCutoff=2024-12-31
stickerCrc=73e91327
```

黑顶山雀真实贴纸为 100352 字节、CRC32 `74597af5`；其页面未提供体长，因此 `length=暂无资料`，体重为 `约11克`。

## 8. 主机验证

```bash
python3 tools/verify_species_map.py
python3 tools/verify_bird_names.py
.venv/bin/python tools/verify_birdnet_protocol.py
.venv/bin/python tools/verify_birdnet_bridge.py
```

真实模型自测（WAV 需先裁为一个 3 秒窗口）：

```bash
BIRDNET_APP_DATA="$PWD/.superpowers/birdnet-cache/models" \
  .venv/bin/python tools/birdnet_bridge.py \
  --self-test .superpowers/birdnet-cache/soundscape-3s.wav --cache
```

测试覆盖帧分片、垃圾恢复、CRC、重复/乱序块、BirdNET 1.6.0 结构化结果、未知物种、缺字段、中文/英文 Bird Album 页面、许可降级和 RGB565 字节序。完整设备流程还需后续验证实录音质、共享 I2S 时钟恢复、TF 故障、USB 重连和结果页面。

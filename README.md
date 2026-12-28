# arc-tools

面向建筑、室内、景观与鸟瞰表现的 ComfyUI 自定义节点包。你可以用它为模型截图、手绘线稿和实景照片选择不同的提示词模板，在清稿时保护线条细节，并将用户要求、参考图信息和人物位置合并到绘图提示词中。

插件提供 9 个节点。分类回答、清稿图和提示词模板由工作流提供，视觉识别、文本生成与图像采样由相应的模型节点完成。也可以单独使用采样步数节点。

## 快速安装

激活 **ComfyUI 使用的 Python 环境**，在 ComfyUI 根目录执行以下命令。

> 已安装 `opencv-python` 或 `opencv-contrib-python` 等其他 OpenCV 包时，先看下方的[依赖检查](#依赖检查)，避免重复安装 `cv2`。

```bash
cd custom_nodes
git clone https://github.com/zhiaixu2009/comfy-arc-tools.git arc-tools
cd arc-tools
python -m pip install -r requirements.txt
```

也可以下载仓库 ZIP，解压到 `ComfyUI/custom_nodes/arc-tools/`。确认该目录下能直接看到 `__init__.py` 和 [requirements.txt](requirements.txt)，然后在该目录执行上面的 pip 命令。

**Windows 便携版**可在包含 `python_embeded` 和 `ComfyUI` 的目录打开 PowerShell，使用自带解释器安装依赖。

```powershell
.\python_embeded\python.exe -m pip install -r .\ComfyUI\custom_nodes\arc-tools\requirements.txt
```

重启 ComfyUI 并刷新页面，搜索 **Arc ·** 或打开 **arc-tools / 建筑可视化**。

## 运行依赖

| 组件与上游仓库 | 用途 | 安装说明 |
| --- | --- | --- |
| [ComfyUI](https://github.com/Comfy-Org/ComfyUI) | 节点注册、按需执行和分支控制 | 需要支持惰性输入、`check_lazy_status` 和 `comfy_execution.graph.ExecutionBlocker` 的版本 |
| [PyTorch](https://github.com/pytorch/pytorch) · `torch` | 读写 ComfyUI 图像张量 | 沿用 ComfyUI 环境中与设备匹配的版本 |
| [NumPy](https://github.com/numpy/numpy) · `numpy` | 计算图像特征、亮度分布和局部掩膜 | 通常随 ComfyUI 安装 |
| [OpenCV](https://github.com/opencv/opencv) · [Python 安装包](https://github.com/opencv/opencv-python) · `cv2` | 检测线段、分析窗框分布、修复线稿 | 默认安装 `opencv-python-headless>=4.5.4.60` |

### 依赖检查

OpenCV 的标准版、扩展版和无图形界面版共用 `cv2` 模块。pip 按包名判断依赖，无法自动识别这些替代版本。如果已经安装其他 OpenCV 包，在 ComfyUI 的 Python 环境中运行以下检查。

```bash
python -c "import torch, numpy, cv2; print(torch.__version__, numpy.__version__, cv2.__version__); cv2.createLineSegmentDetector()"
```

如果能正常打印版本且没有报错，就可以沿用现有环境，跳过 pip 安装。插件本身不下载模型权重。下文的外部扩展和模型按需安装。

## 快速开始

**只切换采样步数**时，将「Arc · 采样步数」的整数输出连接到采样器的 `steps`。可选择 12 步预览或 16 步出图。如果采样器只显示数值框，先将该参数转换为输入端口。

**按场景选择提示词**时，可先用手动模式搭建一条最小流程。

1. 在「场景分类」中选择「建筑精模」和「直接使用底图」。把底图接到 `image`，将「复核任务」接到「场景复核」的 `task`。
2. 把同一张底图接到「场景复核」的 `original`，将「场景」接到「场景与立面分流」的 `scene`。
3. 把「成图方案」接到「场景模板与用户要求」的 `plan`，将底图接到 `original`，把建筑精模系统提示词接到 `architecture`。将 `people_mode` 设为「沿用原分支」，把需要优先实现的修改接到 `request`。
4. 将「最终系统词」和「用户要求」分别接到文本生成节点的系统提示和用户输入。使用双图输入时，第一张为底图，第二张为风格参考图。需要进一步处理绘图词时，将生成结果接到「绘图提示词与调色」的 `generated`。

**接线提示**　这些节点的文本端口均为必接输入。即使手动模式跳过了分类计算，ComfyUI 仍会检查连线。可以用同一个输出空字符串的文本节点连接暂未使用的文本端口。切换到自动模式前，请补齐相应的提问、回答和模板。

## 节点说明

| 节点 | 功能 |
| --- | --- |
| Arc · 场景分类 | 解析分类 JSON 或接收手动选择，输出复核任务与问题 |
| Arc · 场景复核 | 根据简短回答判断空间、视角及图像来源，并选择立面复核问题 |
| Arc · 手绘清稿任务 | 为手绘草图和精细线稿选择清稿提示词，其他输入跳过清稿分支 |
| Arc · 线稿细节保护 | 草图采用补形结果，精细线稿在原稿上局部修复，保留原图分辨率 |
| Arc · 渲染底图选择 | 按场景选用原始底图或清稿结果 |
| Arc · 场景与立面分流 | 根据场景、立面完成度和塔群关系选择成图方案 |
| Arc · 场景模板与用户要求 | 选取模板，合并参考屋顶、原稿人物和用户要求 |
| Arc · 绘图提示词与调色 | 结合底图与参考图整理绘图提示词，输出颜色匹配强度 |
| Arc · 采样步数 | 输出 12 或 16 的整数步数 |

节点之间通过 `ARC_REVIEW`、`ARC_SCENE` 和 `ARC_RENDER` 传递复核任务、场景和成图方案。需要查看判断依据时，可将「分类原文」「复核说明」「实际分流」接到文本预览节点。

## 自动分类与复核

将「场景分类」的 `target` 设为「自动识别」，将视觉模型生成的 JSON 字符串接到 `classification`。

```json
{
  "线稿类型": "SU模型线稿",
  "细分类型": "体块模型",
  "设计类型": "建筑",
  "视角类型": "人视"
}
```

| 线稿类型 | 细分类型 |
| --- | --- |
| 手绘线稿 | 手绘草图、精细线稿 |
| SU模型线稿 | 体块模型、精细模型 |
| 照片底图 | `null` 表示需要复核来源，实景照片表示已确认实拍 |

`设计类型` 支持建筑、室内、景观。`视角类型` 支持人视、鸟瞰。无法解析分类或确认建筑立面类型时，使用建筑精模模板。

将「复核问题」与底图送入视觉模型，回答接到「场景复核」的 `review`。各项判断建议只输出一个标签，避免把说明文字放在标签之前。

| 输入端口 | 期望内容 |
| --- | --- |
| `color`、`ink` | 区分照片、模型和线稿的提问，回答为「照」「模」或「线」 |
| `space` | 区分室内和庭院的提问，可回答「室内」「庭院」「外观」或「鸟瞰」 |
| `volume` | 判断体块模型空间的提问，可回答「建筑」「室内」「景观」或「鸟瞰」 |
| `view` | 判断视角的提问，建议直接回答「景观」「鸟瞰」或「人视」 |
| `site` | 判断场地完成度的提问，回答为「待建」或「建成」 |
| `source`、`garden` | 来源回答为「实拍」或「表现图」。园门复核回答「园门」时转入景观 |
| `model_query`、`sketch_query`、`frame_query` | 分别用于模型、手绘开口、密集窗框的立面提问 |
| `facade` | 使用原稿判断立面完成度，回答「建筑精模」或「建筑体块」，也可用 `DETAIL` 或 `MASS` |
| `towers` | 体块组合回答「楼群」时使用共用裙房模板，「单体」「双塔」「其他」使用常规模板 |

手绘清稿和场景分类可配合使用。将「手绘清稿任务」输出送入图像编辑分支，编辑结果接到「线稿细节保护」的 `generated`，再把清稿结果接到「渲染底图选择」的 `cleaned`。保留原稿供立面判断和人物检测使用。

## 模板与用户要求

「场景模板与用户要求」按成图方案读取对应的系统提示词。各个模板都由外部文本节点提供，可以独立编辑。

| 模板端口 | 场景 |
| --- | --- |
| `architecture`、`massing`、`podium` | 建筑精模、建筑体块、塔群共用裙房 |
| `interior`、`aerial` | 室内、鸟瞰 |
| `landscape`、`courtyard` | 景观、围合庭院 |
| `photo`、`built_garden`、`unfinished_garden` | 实景保形、已建景观、待建场地补植 |

- 将同一份用户原文接到两个提示词节点的 `request`。可填写“保留开窗和机位，改成雨后傍晚”，也可留空。填写后优先处理用户要求，并跳过部分自动细节修正。
- 鸟瞰模板可按顺序写入 `【参考可见绿顶】`、`【参考未见绿顶】`、`【共用】` 三个段落标记。`roof` 接收「绿顶」或「无绿顶」。未使用完整标记时保留整段模板。
- 室内体块可将参考图的顶棚描述接到 `ceiling`。参考图看不到顶棚时传入 `NONE`。
- 「绘图提示词与调色」同时接收「成图方案」、原稿、风格参考图和「人物复核」文本。将「实际绘图词」接到文本编码节点，将「调色强度」接到颜色匹配节点的强度输入。

## 可选人物检测

如果只使用模板中的人物描述，选择「沿用原分支」，将 `figures` 和 `boxes` 各接一个内容为 `[]` 的字符串。需要定位底图中的人物时，可使用 [ComfyUI-SAM3](https://github.com/PozzettiAndrea/ComfyUI-SAM3) 或输出同样格式的检测节点。

1. 按扩展仓库说明安装 ComfyUI-SAM3。模型项目为 [Meta SAM 3](https://github.com/facebookresearch/sam3)。扩展的 `LoadSAM3Model` 可下载 [sam3.safetensors 权重](https://huggingface.co/apozz/sam3-safetensors)，也可按扩展说明放入 `ComfyUI/models/sam3/`。
2. 将模型配置与原始底图接到 `SAM3Grounding`（SAM3 Text Segmentation），检测词填写 `person`。
3. 将 `scores` 接到「场景模板与用户要求」的 `figures`，将 `boxes` 接到 `boxes`，同一张原图接到 `original`。选择「识别底图人物」。
4. 将输出「人物复核」接到「绘图提示词与调色」的 `figures`。此处传递的是处理后的人物描述。

检测结果使用两个顺序一致的 JSON 字符串。置信度示例为 `[0.92]`，检测框示例为 `[[120, 80, 230, 410]]`，坐标依次为左、上、右、下，单位为原图像素。没有目标时两项均传入 `[]`。

建筑人视、室内和景观模板可以使用人物信息。插件过滤重复框、宽高比大于 1.65 的框、置信度低于 0.45 或可见高度不足画面 8% 的目标，将有效位置用于人物重绘提示。人物外观和遮挡效果由下游图像模型生成。

## 可搭配的 ComfyUI 扩展

以下扩展按工作流需要选装。使用 ComfyUI 自带节点或其他兼容节点也能传递相应数据。

| 扩展仓库 | 常见用途 |
| --- | --- |
| [ComfyUI-EditUtils](https://github.com/lrzjason/ComfyUI-EditUtils) | 图像尺寸处理与编辑提示词编码 |
| [ComfyUI-KJNodes](https://github.com/kijai/ComfyUI-KJNodes) | 使用 ColorMatch 接收调色强度 |
| [ComfyUI_LayerStyle](https://github.com/chflame163/ComfyUI_LayerStyle) | 组合底图、参考图与输出图 |
| [ComfyUI-Impact-Pack](https://github.com/ltdrdata/ComfyUI-Impact-Pack) | 提供整数参数与流程控制节点 |
| [ComfyUI-Custom-Scripts](https://github.com/pythongosssss/ComfyUI-Custom-Scripts) | 使用 Show Text 查看分类结果和提示词 |

## 常见问题

**搜索不到 Arc 节点**

检查插件目录层级和 ComfyUI 启动日志。若缺少 `cv2`，确认安装依赖时使用了正确的 Python 环境。若找不到 `ExecutionBlocker`，请检查 ComfyUI 版本。

**手动选择之后仍提示缺少输入**

按需执行只控制运行时计算。请先接全必需端口，再检查未使用的分支是否单独连接了预览或保存节点。

**批量图像得到相同的判断**

场景特征和参考色彩分析使用批次中的首张图像。不同场景需要分别执行。精细线稿修复会逐张处理，清稿批量应与原稿一致，也可以共用一张清稿图。

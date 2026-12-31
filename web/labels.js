import { app } from "../../scripts/app.js";

// Display names only. Socket keys and widget values remain the Python API keys.
const LABELS = {
    "*": {
        "original": "原始底图", "reference": "风格参考图", "scene": "复核后场景",
        "plan": "成图方案", "request": "用户提示词", "style": "参考策略",
        "quality": "质量", "protect_framing": "构图保护", "optimize_prompt": "提示词优化开关",
        "people_mode": "人物处理方式", "figures": "人物检测置信度", "boxes": "人物检测框",
        "roof": "屋顶绿化判断", "survey": "清稿指令"
    },
    "ArcInputControl": {
        "enhancement": "参考图增强强度", "correction": "参考图颜色校正",
        "design_type": "底图设计类型", "drawing_type": "底图线稿类型",
        "user_prompt": "用户提示词", "resolution": "分辨率", "people_mode": "保留底图人物",
        "shape_strength": "体块保形强度"
    },
    "ArcDesignInput": {
        "target": "场景类型", "preparation": "底图预处理", "image": "原始底图",
        "classification": "初步分类结果", "manual_control": "底图控制",
        "color": "彩色底图来源问题", "ink": "黑白描边问题", "space": "空间类型问题",
        "view": "场景视角问题", "volume": "体块空间问题", "site": "场地完成度问题"
    },
    "ArcSceneReview": {
        "task": "复核任务", "review": "场景复核回答", "source": "图像来源判断",
        "garden": "园林构架判断", "model_query": "模型立面问题",
        "sketch_query": "线稿开口问题", "frame_query": "成组窗框问题"
    },
    "ArcSketchInput": {"sketch": "草图补形系统词", "linework": "线稿清理系统词"},
    "ArcSketchRestore": {"generated": "清稿生成图"},
    "ArcDesignImage": {"cleaned": "清稿结果"},
    "ArcFacadeRoute": {"facade": "立面类型判断", "towers": "塔群组合判断"},
    "ArcDesignBrief": {
        "architecture": "建筑精模模板", "massing": "建筑体块模板", "interior": "室内模板",
        "landscape": "景观模板", "aerial": "鸟瞰模板", "podium": "共用裙房模板",
        "courtyard": "围合庭院模板", "photo": "实景照片模板",
        "built_garden": "已建景观模板", "unfinished_garden": "待建场地补植模板"
    },
    "ArcAdaptiveBrief": {
        "architecture": "建筑精模模板组", "massing": "建筑体块模板组",
        "spaces": "室内、景观与鸟瞰模板组", "photos": "实景照片模板组",
        "sketch_notes": "手绘与线稿补充词", "street_notes": "街景与首层补充词",
        "gradient": "立面渐变判断", "street": "街景配景判断", "night": "时段与近景人物判断",
        "curve": "立面曲线判断", "facade_survey": "立面曲线与场地判断"
    },
    "ArcMassingEdges": {
        "base": "渲染底图", "softening": "体块边缘柔化", "selection": "参考图执行说明"
    },
    "ArcRenderPrompt": {
        "generated": "生成的绘图词", "ceiling": "参考顶棚描述", "figures": "人物复核",
        "manual_color_strength": "手动调色强度", "scene_refinement": "局部细节修正",
        "steps": "末次采样步数", "framing": "构图保护设定"
    },
    "ArcReferenceViews": {
        "base": "渲染底图", "vision": "反推参考处理", "sampling": "采样参考范围",
        "detail_edge": "精模参考长边", "massing_edge": "体块参考长边", "default_edge": "默认参考长边",
        "manual_edge": "统一参考长边", "similarity_control": "相似度自动调整",
        "medium_threshold": "中档阈值", "high_threshold": "高档阈值", "selection": "选词说明"
    }
};

const definitions = new Map();

function setLabel(item, label) {
    if (label && (!item.label || item.label === item.name)) item.label = label;
}

function labelNode(node) {
    const labels = definitions.get(node.comfyClass ?? node.type);
    if (!labels) return;
    for (const input of node.inputs ?? []) setLabel(input, labels.inputs[input.name]);
    for (const widget of node.widgets ?? []) setLabel(widget, labels.inputs[widget.name]);
    node.outputs?.forEach((output, index) => setLabel(output, labels.outputs[index]));
}

app.registerExtension({
    name: "arc-tools.ChineseLabels",
    beforeRegisterNodeDef(_type, def) {
        if (!def.category?.startsWith("arc-tools / ")) return;
        const inputs = {};
        for (const [key, spec] of Object.entries({ ...def.input.required, ...def.input.optional })) {
            // Text groups already expose their Chinese field names as placeholders.
            const options = spec[1] ??= {};
            const label = LABELS[def.name]?.[key] ?? options.placeholder ?? LABELS["*"][key];
            if (!label) continue;
            inputs[key] = label;
            options.display_name = label;
            if (spec[0] === "BOOLEAN") {
                options.label_on ??= "开启";
                options.label_off ??= "关闭";
            }
        }
        definitions.set(def.name, { inputs, outputs: def.output_name });
    },
    nodeCreated: labelNode,
    loadedGraphNode: labelNode
});

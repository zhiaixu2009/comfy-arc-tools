"""Legacy input choices and typed manual overrides for design workflows."""
import json


ENHANCEMENT = {"自动": -1, "高": 1024, "中": 512, "低": 256}
CORRECTION = {"自动": -1.0, "高": 0.7, "中": 0.5, "低": 0.3}
DESIGNS = {"自动识别": -1, "建筑设计": 0, "室内设计": 1, "景观设计": 2, "规划设计": 3}
DRAWINGS = {"自动识别": -1, "手绘线稿": 0, "体块线稿": 1, "精细线稿": 2, "真实照片": 3}
QUALITY = {"高": 16, "中": 12, "低": 8}
FRAMING = {"自动": -1.0, "高": 0.94, "中": 0.96, "低": 1.0}
SOFTENING = {"高": 0.0, "中": 0.25, "低": 0.5}
RESOLUTION = {"高": 2560, "中": 2048, "低": 1536}
PEOPLE_MODES = ("识别底图人物", "沿用原分支")


def values(enhancement, correction, design_type, drawing_type, quality="中", protect_framing="自动",
           optimize_prompt=True, user_prompt="", resolution="高", people_mode=True, shape_strength="中"):
    control = {"design_type": DESIGNS[design_type], "drawing_type": DRAWINGS[drawing_type]}
    return (ENHANCEMENT[enhancement], CORRECTION[correction], json.dumps(control),
            QUALITY[quality], FRAMING[protect_framing], user_prompt, optimize_prompt, RESOLUTION[resolution],
            PEOPLE_MODES[0] if people_mode else PEOPLE_MODES[1], SOFTENING[shape_strength])


def parse(control):
    """Keep valid fields even if a different dimension is missing or invalid."""
    if isinstance(control, str) and control.strip():
        try:
            control = json.loads(control)
        except (ValueError, RecursionError):
            return -1, -1
    if not isinstance(control, dict):
        return -1, -1

    def code(key, label, choices):
        value = control.get(key, control.get(label))
        if type(value) is int and value in choices.values():
            return value
        if isinstance(value, str):
            name = value.strip()
            if name in ("0", "1", "2", "3"):
                return int(name)
            return choices.get(name, -1)
        return -1
    return code("design_type", "底图设计类型", DESIGNS), code("drawing_type", "底图线稿类型", DRAWINGS)


def color_strength(automatic, manual):
    if manual <= -1:
        return float(automatic)
    return max(0.0, min(1.0, float(manual)))


def scaled_edge(preset, similarity, medium, high):
    if not 0 <= medium < high <= 1:
        raise ValueError("相似度阈值需满足 0 ≤ 中档 < 高档 ≤ 1。")
    if similarity < medium:
        return max(128, preset), "低"
    divisor, label = (4, "高") if similarity >= high else (2, "中")
    # Round to the nearest multiple of 16. Halfway values go up.
    return max(128, ((preset + 8 * divisor) // (16 * divisor)) * 16), label


def project_constants(request):
    """Keep independent control changes out of unrelated ComfyUI cache keys.

    Only project literal controls on direct connections in the submitted
    execution graph. Leave live connections and saved workflow data untouched.
    """
    graph = request.get("prompt") if isinstance(request, dict) else None
    if not isinstance(graph, dict):
        return request
    constants = {}
    for key, node in graph.items():
        if not isinstance(node, dict) or not isinstance(node.get("inputs"), dict):
            return request
        if node.get("class_type") == "ArcInputControl":
            if (not isinstance(node["inputs"].get("user_prompt", ""), str)
                    or not isinstance(node["inputs"].get("optimize_prompt", True), bool)
                    or not isinstance(node["inputs"].get("people_mode", True), bool)):
                continue
            try:
                constants[key] = values(**node["inputs"])
            except (KeyError, TypeError):
                # Linked widgets or unknown selections need normal host validation.
                continue
    if not constants:
        return request

    ports = {"ArcDesignInput": {"manual_control": 2, "optimize_prompt": 6},
             "ArcReferenceViews": {"manual_edge": 0}, "ArcAdaptiveBrief": {"request": 5, "people_mode": 8},
             "ArcMassingEdges": {"softening": 9},
             "ArcRenderPrompt": {"manual_color_strength": 1, "steps": 3, "framing": 4, "request": 5},
             "KSampler": {"steps": 3},
             "Flux3KleinConfigPreparer_EditUtils": {"ref_longest_edge": 7}}
    for key, node in graph.items():
        for name, index in ports.get(node.get("class_type"), {}).items():
            source = node["inputs"].get(name)
            if (not isinstance(source, list) or len(source) != 2 or source[1] != index
                    or not isinstance(source[0], str) or source[0] not in constants):
                continue
            value = constants[source[0]][index]
            if index == 1 and value >= 0:
                # Avoid resampling for a color-only change.
                readers = [(other, field) for other in graph.values()
                           for field, link in other.get("inputs", {}).items() if link == [key, 1]]
                if readers and all(n.get("class_type") == "ColorMatch" and f == "strength" for n, f in readers):
                    for reader, field in readers:
                        reader["inputs"][field] = value
                    value = -1.0
            node["inputs"][name] = value
    return request

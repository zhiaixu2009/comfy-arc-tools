"""Scene classification, review gates and prompt selection for arc-tools.

Only the four declared fields are read from automatic model output. A manual
selection comes from a separate input and cannot be set by the model.
"""

import json
from typing import NamedTuple


_FIELDS = ("线稿类型", "细分类型", "设计类型", "视角类型")
_LEVELS = {
    "手绘线稿": ("手绘草图", "精细线稿"),
    "SU模型线稿": ("体块模型", "精细模型"),
    "照片底图": (None, "实景照片"),
}
_MANUAL = {
    # Values are prompt slots, independent of the position in the menu.
    "建筑精模": (0, "建筑", "精细模型"),
    "建筑体块": (1, "建筑", "体块模型"),
    "建筑体块 · 塔群共用裙房": (5, "建筑", "体块模型"),
    "室内 · 精细模型": (2, "室内", "精细模型"),
    "室内 · 体块模型": (2, "室内", "体块模型"),
    "景观": (3, "景观", "精细模型"),
    "景观 · 围合庭院": (6, "景观", "精细模型"),
    "鸟瞰": (4, "建筑", "精细模型"),
    "实景照片 · 现场保形": (7, "建筑", "实景照片"),
    "实景照片 · 景观人视": (8, "景观", "实景照片"),
    "其他 · 按建筑精模": (0, "建筑", "精细模型"),
}
TARGETS = ("自动识别", *_MANUAL)
PREPS = ("直接使用底图", "手绘草图 · 补形", "精细线稿 · 清稿")
_INITIAL = ("建筑人视精模", "建筑人视体块", "手绘", "室内", "鸟瞰", "景观", "实景照片", "其他")
_PHOTO_MODES = ("彩色室内", "黑白描边")
_DESIGNS = (("建筑", "人视"), ("室内", "人视"), ("景观", "人视"), ("建筑", "鸟瞰"))
_DRAWINGS = (("手绘线稿", "手绘草图"), ("SU模型线稿", "体块模型"),
             ("SU模型线稿", "精细模型"), ("照片底图", "实景照片"))


def _label(value):
    return str(value or "").strip(' \t\r\n。"“”.《》「」')


def _read_object(raw):
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return {}
    text = raw.strip().lstrip("\ufeff")
    try:
        obj = json.loads(text)
    except (ValueError, RecursionError):
        # Accept surrounding prose/code fences, but not multiple responses.
        try:
            obj = json.loads(text[text.index("{"):text.rindex("}") + 1])
        except (ValueError, RecursionError):
            return {}
    return obj if isinstance(obj, dict) else {}


def classify(raw, target="自动识别", prep="直接使用底图"):
    """Return a scene dictionary. Only an unusable result activates fallback."""
    if target != TARGETS[0]:
        if target not in _MANUAL:
            target = "其他 · 按建筑精模"
        slot, design, level = _MANUAL[target]
        kind = "照片底图" if slot in (7, 8) else "SU模型线稿"
        if kind != "照片底图" and not target.startswith("其他") and prep in PREPS[1:]:
            kind, level = "手绘线稿", prep.split(" ")[0]
        return dict(线稿类型=kind, 细分类型=level, 设计类型=design,
                    视角类型="鸟瞰" if slot == 4 else "人视", 手动选择=target, 选词编号=slot)

    obj = _read_object(raw)
    kind, level, design, view = (
        value.strip() if isinstance(value, str) else value
        for value in map(obj.get, _FIELDS)
    )
    if kind in ("手绘草图", "精细线稿", "体块模型", "精细模型"):
        # A subtype in the first position already encodes both fields.
        level = kind
        kind = "手绘线稿" if level in _LEVELS["手绘线稿"] else "SU模型线稿"
    if kind == "照片底图" and level in ("", "null"):
        level = None
    if not obj:
        error = "分类为空或无法解析"
    elif design not in ("建筑", "室内", "景观"):
        error = "设计类型未识别"
    elif view not in ("人视", "鸟瞰"):
        error = "视角类型未识别"
    elif not isinstance(kind, str) or level not in _LEVELS.get(kind, ()):
        error = "线稿类型或细分组合未识别"
    else:
        return dict(zip(_FIELDS, (kind, level, design, view)))
    return dict(线稿类型="其他", 细分类型="精细模型", 设计类型="建筑",
                视角类型="人视", 兜底原因=error)


def needs_classification(target, design, drawing, prep=None):
    """Read the model only for a missing dimension or an unresolved sketch subtype."""
    if drawing == 0:
        return not (target in _MANUAL and classify(None, target, prep)["线稿类型"] == "手绘线稿")
    return target == TARGETS[0] and (design == -1 or drawing == -1)


def classify_controlled(raw, target, prep, design, drawing):
    """Merge each dimension independently: external choice, local target, then model."""
    if design == drawing == -1:
        return classify(raw, target, prep)

    obj = {k: v.strip() if isinstance(v, str) else v for k, v in _read_object(raw).items() if k in _FIELDS}
    local = classify(None, target, prep) if target in _MANUAL else None
    if local:
        pair = local["设计类型"], local["视角类型"]
        if design == -1:
            design = _DESIGNS.index(pair)
        if drawing == -1:
            if _DESIGNS[design] == pair:
                # Keep local refinements such as a courtyard or a podium.
                local["底图控制"] = dict(design_type=design, drawing_type=-1)
                return local
            drawing = (0 if local["线稿类型"] == "手绘线稿" else
                       _DRAWINGS.index((local["线稿类型"], local["细分类型"])))

    if design >= 0:
        space, view = _DESIGNS[design]
    else:
        space, view = obj.get("设计类型"), obj.get("视角类型")
        if space not in ("建筑", "室内", "景观"):
            space = "建筑"
        if view not in ("人视", "鸟瞰"):
            view = "人视"

    if drawing == -1:
        # Supply only the missing medium. Invalid design fields must not mask it.
        scene = classify(dict(线稿类型=obj.get("线稿类型"), 细分类型=obj.get("细分类型"),
                              设计类型=space, 视角类型=view))
        if scene["线稿类型"] == "其他":
            drawing = 2
    if drawing >= 0:
        kind, level = _DRAWINGS[drawing]
        if drawing == 0:
            source = local if local and local["线稿类型"] == kind else obj
            if source.get("细分类型") == "精细线稿" or source.get("线稿类型") == "精细线稿":
                level = "精细线稿"
        scene = dict(线稿类型=kind, 细分类型=level, 设计类型=space, 视角类型=view)
    scene["底图控制"] = dict(design_type=design, drawing_type=drawing)
    return scene


def _design_locked(scene):
    return scene.get("底图控制", {}).get("design_type", -1) >= 0


def _facade_override(scene):
    if scene["设计类型"] != "建筑" or scene["视角类型"] != "人视":
        return ""
    code = scene.get("底图控制", {}).get("drawing_type")
    return {1: "建筑体块", 2: "建筑精模"}.get(code, "")


def _use_photo_template(scene):
    # Interior and planning controls use the original photograph with their own
    # spatial templates. Automatic-only classification retains its photo route.
    return scene["细分类型"] == "实景照片" and not (
        "底图控制" in scene and (scene["视角类型"] == "鸟瞰" or scene["设计类型"] == "室内"))


def review_mode(scene, image_hint=""):
    """Choose a single visual review. Source confirmation is a separate gate."""
    kind, level, design, view = (scene.get(k) for k in _FIELDS)
    if scene.get("手动选择") or view != "人视":
        return "沿用初判"
    if kind == "照片底图" and level is None:
        if design == "景观":
            return "场地完成度"
        if design == "室内" and image_hint != "灰度照片":
            return "黑白描边" if image_hint == "黑白描边" else "彩色室内"
    if kind in ("SU模型线稿", "手绘线稿") and not _design_locked(scene):
        if image_hint == "独立模型视角":
            return image_hint
        if design == "室内":
            return "室内与庭院"
        if design == "建筑":
            return "体块空间" if level == "体块模型" else "建筑视角"
    return "沿用初判"


def image_hint(image, scene):
    """Measure only ambiguous images. The hint selects a question, never a route."""
    mode = review_mode(scene)
    photo = mode == "彩色室内"
    if not photo and not (scene.get("线稿类型") == "SU模型线稿"
                          and mode in ("室内与庭院", "体块空间")):
        return ""
    import cv2
    import numpy as np

    rgb = image[0, :, :, :3]
    if hasattr(rgb, "detach"):
        rgb = rgb.detach().float().cpu().numpy()
    if photo:
        h, w = rgb.shape[:2]
        scale = min(1, 960 / max(h, w))
        if scale < 1:
            size = (max(1, round(w * scale)), max(1, round(h * scale)))
            rgb = cv2.resize(rgb, size, interpolation=cv2.INTER_AREA)
        pixels = np.rint(rgb * 255).clip(0, 255).astype(np.uint8)
        if np.mean(np.ptp(pixels, axis=2) > 10) > 0.03:
            return "彩色室内"
        gray = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)

        def ink(a):
            if a.shape[1] < 5:
                return 0
            return np.mean((a[:, 2:-2] <= 30) & (a[:, :-4] > 110) & (a[:, 4:] > 110))

        strokes = ink(gray) + ink(gray.T)
        if strokes >= .0015 and (gray.std() >= 65 or np.mean(gray >= 240) > .55):
            return "黑白描边"
        return "灰度照片"

    # Look for a shared viewport background and ground break on both sides.
    a = cv2.resize(rgb, (128, 96), interpolation=cv2.INTER_AREA)
    edges = np.concatenate((a[:, 2:8], a[:, -8:-2]), axis=1)
    sides = np.median(edges, axis=1)
    uniform = np.max(abs(edges - sides[:, None]), axis=(1, 2)) < .06
    jumps = np.max(abs(sides[4:] - sides[:-4]), axis=1)
    cut = int(np.argmax(jumps[35:87])) + 37
    foreground = np.max(abs(a[:, 12:-12] - sides[:, None]), axis=2) > .08
    if (np.mean(uniform[9:90]) > .86 and jumps[cut - 2] > .085
            and np.mean(foreground[10:cut]) > .07 and np.mean(foreground[cut+5:]) < .17):
        return "独立模型视角"
    return ""


def has_mixed_strokes(image):
    """Gate a room-perspective hint, without classifying the scene from its strokes."""
    import cv2
    import numpy as np

    rgb = image[0, :, :, :3]
    if hasattr(rgb, "detach"):
        rgb = rgb.detach().float().cpu().numpy()
    h, w = rgb.shape[:2]
    scale = min(1, 512 / max(h, w))
    if scale < 1:
        rgb = cv2.resize(rgb, (max(1, round(w * scale)), max(1, round(h * scale))),
                         interpolation=cv2.INTER_AREA)
    gray = rgb.mean(axis=2)
    dx, dy = (np.abs(np.diff(gray, axis=i)).sum() for i in (1, 0))
    # Leave a one-directional silhouette to the original, neutral space question.
    return bool(2 * min(dx, dy) > max(dx, dy))


def has_color_fills(image):
    """Detect broad areas of flat color on a fine drawing, ignoring paper tint and isolated strokes."""
    import numpy as np

    h, w = image.shape[1:3]
    rgb = image[0, ::max(1, h // 160), ::max(1, w // 160), :3]
    if min(rgb.shape[:2]) < 2:
        return False
    if hasattr(rgb, "detach"):
        rgb = rgb.detach().float().cpu().numpy()
    color = np.ptp(rgb[:-1, :-1], axis=2) > .12
    flat = np.max(abs(rgb[:-1, :-1] - rgb[1:, 1:]), axis=2) < .02
    return bool(np.mean(color & flat) > .10)


def repeated_frames(image):
    """Select a window-sensitive question, never a class, on dense line drawings.

    Look for distributed upright strokes in the centre rather than the total
    amount of ink. A narrow hatch or one very detailed storey counts only once.
    """
    import cv2
    import numpy as np

    rgb = image[0, :, :, :3]
    if hasattr(rgb, "detach"):
        rgb = rgb.detach().float().cpu().numpy()
    gray = cv2.cvtColor(np.rint(rgb * 255).clip(0, 255).astype(np.uint8), cv2.COLOR_RGB2GRAY)
    center = cv2.resize(gray, (960, 960), interpolation=cv2.INTER_AREA)[96:-96, 192:-192]
    lines = cv2.createLineSegmentDetector(0).detect(center)[0]
    if lines is None:
        return False
    lines = lines.reshape(-1, 4)
    dx, dy = abs(lines[:, 2:] - lines[:, :2]).T
    uprights = lines[(dx < .22 * dy) & (dy > 9) & (dy < 100)]
    # One vote per spatial cell. Suppress long outline edges and tiny specks.
    cells = np.zeros((8, 24), dtype=bool)
    centers = (uprights[:, :2] + uprights[:, 2:]) * .5
    cells[(centers[:, 1] // 96).astype(int), (centers[:, 0] // 24).astype(int)] = True
    return bool(np.count_nonzero(cells.sum(axis=1) >= cells.shape[1] / 2) >= cells.shape[0] / 2)


def needs_source(scene, mode, answer=""):
    """Skip the extra source pass if review already confirmed viewport or linework."""
    return (not scene.get("手动选择") and scene.get("线稿类型") == "照片底图"
            and scene.get("细分类型") is None
            and not (mode in _PHOTO_MODES and _label(answer) in ("线", "线稿", "模", "模型")))


def review(scene, mode, answer="", source=""):
    """Apply only exact review labels and leave the original scene available for audit."""
    data = scene.copy()
    if scene.get("手动选择"):
        return data, "手动指定 · " + scene["手动选择"], False
    answer = _label(answer)
    note = "沿用初判"
    if (mode in _PHOTO_MODES and answer in ("模", "模型", "线", "线稿")
            and scene.get("底图控制", {}).get("drawing_type", -1) < 0):
        if answer in ("模", "模型"):
            data.update(线稿类型="SU模型线稿", 细分类型="精细模型")
            note = "确认视口模型"
        else:
            data.update(线稿类型="手绘线稿", 细分类型="精细线稿")
            note = "确认精细线稿"
    elif not _design_locked(scene) and mode in (*_PHOTO_MODES, "室内与庭院", "建筑视角", "体块空间", "独立模型视角"):
        if answer == "鸟瞰":
            data.update(设计类型="建筑", 视角类型="鸟瞰")
            note = "俯看屋顶或场地 · 进入鸟瞰"
        elif ((answer == "建筑" and scene["设计类型"] == "室内")
              or (mode == "独立模型视角" and answer == "人视")):
            data.update(设计类型="建筑", 视角类型="人视")
            note = "建筑外观 · 转立面复核"
        elif answer in ("景观", "庭院"):
            data["设计类型"] = "景观"
            note = "露天庭院 · 转为景观" if scene["设计类型"] == "室内" else "园林场地 · 转为景观"
        elif mode == "体块空间" and answer == "室内":
            data["设计类型"] = "室内"
            note = "围合大厅 · 转为室内"
        elif scene["设计类型"] == "室内":
            note = "保留室内初判"
        else:
            note = "保留建筑人视初判"

    if needs_source(scene, mode, answer):
        source = _label(source)
        if source == "实拍":
            data["细分类型"] = "实景照片"
            unfinished = mode == "场地完成度" and answer == "待建"
            note = f"实景照片 · {data['设计类型']} · {data['视角类型']}"
            if mode == "场地完成度":
                note += " · 待建补植" if unfinished else " · 现场保形"
            return data, note, unfinished
        note = "照片候选 · " + (source or "未确认") + " · " + note
    if data["视角类型"] == "鸟瞰" and data["设计类型"] != "建筑":
        note = f"{data['设计类型']}与鸟瞰并存 · 以鸟瞰视角为准"
    return data, note, False


class Plan(NamedTuple):
    index: int
    detail: int
    status: str
    task: str
    level: str
    design: str
    clean: bool
    facade: bool


def plan(scene):
    """Decouple sketch preparation from design completion and final viewpoint."""
    kind, level, design, view = (scene[k] for k in _FIELDS)
    clean = kind == "手绘线稿"
    facade = False
    if kind == "其他":
        index = 7
    elif kind == "照片底图" and _use_photo_template(scene):
        index = 6
    elif view == "鸟瞰":
        index = 4
    elif design == "室内":
        index = 3
    elif design == "景观":
        index = 5
    else:
        index = int(level == "体块模型")
        facade = not scene.get("手动选择") and not _facade_override(scene)
    task = ""
    if clean:
        index = 2
        subject = "" if view == "鸟瞰" and design == "室内" else f"{design}设计，"
        task = f"图1为{subject}{view}视角，{level}。请写出针对本图的编辑指令。"
        if level == "手绘草图":
            if design == "景观":
                task += "请把场地气泡和线圈转译为正式景观设计图中的树冠与种植组团。园路用两条细边线画出合理宽度，保留水系与路网的连接，避免粗实线。"
            elif design == "建筑" and view == "人视":
                task += "请区分真实地物和定位引线。前景若只有几条透视引线，全部抹掉并留白，禁止补成地砖或网格。"
    status = _INITIAL[index]
    if index == 7:
        status += " · " + scene.get("兜底原因", "未识别分类") + " → 建筑精模"
    return Plan(index, int(level == "精细线稿"), status, task, level or "精细模型",
                design, clean, facade)


def needs_tower(scene, facade=""):
    forced = _facade_override(scene)
    if forced:
        return forced == "建筑体块"
    return _label(facade) == "建筑体块" and plan(scene).facade


def resolve(original, scene, facade="", tower="", unfinished=False):
    """Return prompt slot, reference check (0 none, 1 roof, 2 ceiling), status."""
    manual = original.get("手动选择")
    facade = _facade_override(scene) or facade
    if manual:
        slot = _MANUAL[manual][0]
        note = f"手动 · {manual}"
    elif scene["线稿类型"] == "其他":
        slot, note = 0, "其他 · 未识别分类 → 建筑精模"
    elif _use_photo_template(scene):
        if scene["设计类型"] == "景观" and scene["视角类型"] == "人视":
            slot = 9 if unfinished else 8
            note = "实景照片 · 景观人视 · " + ("待建补植" if unfinished else "已建场地")
        else:
            slot, note = 7, "实景照片 · 现场保形"
    elif scene["视角类型"] == "鸟瞰":
        slot, note = 4, "鸟瞰"
    elif scene["设计类型"] == "室内":
        slot, note = 2, "室内"
    elif scene["设计类型"] == "景观":
        if original["设计类型"] == "室内":
            slot, note = 6, "景观 · 围合庭院"
        else:
            slot, note = 3, "景观"
    elif _label(facade) == "建筑体块":
        answer = _label(tower)
        if answer == "楼群":
            slot, note = 5, "建筑体块 · 塔群共用裙房"
        else:
            if answer not in ("单体", "双塔", "其他"):
                answer = "未识别楼群类型，使用常规模板"
            slot, note = 1, f"建筑体块 · {answer}"
    elif _label(facade) == "建筑精模":
        slot, note = 0, "建筑精模"
    else:
        slot, note = 0, "其他 · 未识别立面类型 → 建筑精模"
    ceiling = slot == 2 and (scene["细分类型"] == "体块模型" or manual == "室内 · 体块模型")
    return slot, (1 if slot == 4 else 2 if ceiling else 0), note

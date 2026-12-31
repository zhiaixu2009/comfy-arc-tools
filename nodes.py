"""Typed, demand-driven ComfyUI nodes for design visualisation."""
import json
import re
from typing import NamedTuple

from comfy_execution.graph import ExecutionBlocker
from . import routing as routes
from . import controls, similarity
from .render import (restore_detail, roof_prompt, finish_prompt, guide_instruction, refine_scene,
                     flat_midtones, isolated_facade, automatic_mix)
from .instructions import prepare, finalize, figure_hint
from .presets import PRESETS
from .reference import prepare_reference, curved_massing_base
from .style import Style, select, is_gradient, use_elevation


def port(kind="STRING", *, lazy=False, tip=""):
    options = {"forceInput": True, "lazy": lazy}
    if tip:
        options["tooltip"] = tip
    return kind, options


def choice(value, labels):
    """Use the first complete answer. Never search for a label inside a sentence."""
    token = re.split(r"[。；，,：:\n.!！\s]+", str(value or "").strip(' \t\n\r\u3000"`“”*'), maxsplit=1)[0]
    return token if token in labels else ""


class ReviewInput(NamedTuple):
    original: dict
    mode: str
    direct: bool = False


class Scene(NamedTuple):
    original: dict
    data: dict
    unfinished: bool
    plan: routes.Plan
    frames: bool = False
    direct: bool = False


class RenderPlan(NamedTuple):
    slot: int
    reference_check: int
    data: dict
    frames: bool = False
    direct: bool = False
    towers: str = ""


class ArcNode:
    CATEGORY = "arc-tools / 建筑可视化"
    FUNCTION = "run"


class ArcInputControl(ArcNode):
    DESCRIPTION = "统一设置参考图、底图分类、体块保形、成图分辨率、采样和用户提示词。关闭提示词优化时，直接使用输入原文。"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "enhancement": (list(controls.ENHANCEMENT), {"tooltip": "参考图增强强度。高、中、低分别固定为 1024、512、256。"}),
            "correction": (list(controls.CORRECTION), {"tooltip": "参考图颜色校正。高、中、低分别为 0.7、0.5、0.3。"}),
            "design_type": (list(controls.DESIGNS), {"tooltip": "底图设计类型。规划设计进入鸟瞰。"}),
            "drawing_type": (list(controls.DRAWINGS), {"tooltip": "底图线稿类型。精细线稿指精细模型。手绘原稿请选择手绘线稿。"}),
        }, "optional": {
            "quality": (list(controls.QUALITY), {"default": "中", "tooltip": "质量。高 16 步，中 12 步，低 8 步。"}),
            "protect_framing": (list(controls.FRAMING), {"default": "自动",
                "tooltip": "构图保护。自动按底图判断，手动固定末次降噪强度为高 0.94、中 0.96、低 1.00。"}),
            "optimize_prompt": ("BOOLEAN", {"default": True, "label_on": "开启", "label_off": "关闭",
                "tooltip": "提示词优化开关。开启时自动生成绘图词。关闭时跳过分类、清稿和反推，直接编码原文。"}),
            "user_prompt": ("STRING", {"default": "", "multiline": True, "dynamicPrompts": False,
                "tooltip": "用户提示词。开启优化时优先满足此要求，关闭优化时完整传递原文，包括换行和空白。"}),
            "resolution": (list(controls.RESOLUTION), {"default": "高",
                "tooltip": "分辨率。成图长边为高 2560、中 2048、低 1536 像素。与采样步数和风格参考图尺寸独立。"}),
            "people_mode": ("BOOLEAN", {"default": True, "label_on": "保留底图人物", "label_off": "按原分支处理",
                "tooltip": "开启时按场景识别并保留底图人物。关闭时沿用原分支的人物处理方式。提示词直通时跳过识别。"}),
            "shape_strength": (list(controls.SOFTENING), {"default": "中",
                "tooltip": "体块保形强度。高不柔化，中柔化 0.25，低柔化 0.5。仅调节曲面迁移时适合柔化的白模边缘，不改变采样降噪。"}),
        }}

    RETURN_TYPES = ("INT", "FLOAT", "STRING", "INT", "FLOAT", "STRING", "BOOLEAN", "INT", "COMBO", "FLOAT")
    RETURN_NAMES = ("参考图增强强度", "参考图颜色校正", "底图控制", "末次采样步数", "构图保护设定",
                    "用户提示词", "提示词优化开关", "成图长边", "人物处理方式", "体块边缘柔化")
    run = staticmethod(controls.values)


class ArcDesignInput(ArcNode):
    DESCRIPTION = "外部底图控制优先，其次使用本地手动设置。只为尚未确定的类别或手绘细分请求初判。"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "target": (list(routes.TARGETS), {"tooltip": "自动读取分类结果，或手动指定场景和模板。"}),
            "preparation": (list(routes.PREPS), {"tooltip": "手动模式下选择原图、草图补形或精细线稿清理。实景照片和其他类型始终使用原图。"}),
            "image": port("IMAGE", tip="未经清稿的原始底图。"),
            "classification": port(lazy=True, tip="上游模型输出的 JSON 字符串，包含线稿类型、细分类型、设计类型和视角类型。"),
            "color": port(tip="用于区分彩色室内照片、模型与线稿的提问。"),
            "ink": port(tip="用于区分黑白照片与描边线稿的提问。"),
            "space": port(tip="用于区分室内、露天庭院与建筑外观的提问。"),
            "view": port(tip="用于区分景观、鸟瞰与建筑人视的提问。"),
            "volume": port(tip="用于判断体块模型空间和视角的提问。"),
            "site": port(tip="用于区分待建与已建场地的提问。"),
        }, "optional": {"manual_control": port(tip="输入控制的底图控制 JSON。两个维度均可单独指定。"),
                        "optimize_prompt": port("BOOLEAN", tip="接输入控制的提示词优化开关，未连接时默认开启。")}}

    RETURN_TYPES = ("ARC_REVIEW", "STRING", "STRING")
    RETURN_NAMES = ("复核任务", "复核问题", "分类原文")

    def check_lazy_status(self, target, classification=None, manual_control=None, preparation=None,
                          optimize_prompt=True, **kw):
        if not optimize_prompt:
            return []
        design, drawing = controls.parse(manual_control)
        needed = routes.needs_classification(target, design, drawing, preparation)
        return ["classification"] if needed and classification is None else []

    def run(self, target, preparation, image, color, ink, space, view, volume, site, classification=None,
            manual_control=None, optimize_prompt=True):
        design, drawing = controls.parse(manual_control)
        if not optimize_prompt:
            data = routes.classify_controlled(None, target, preparation, design, drawing)
            note = "原文直通 · 跳过自动分类"
            if data["线稿类型"] == "其他":
                note += " · 使用建筑精模参考设置"
            return ReviewInput(data, "原文直通", direct=True), "", note
        data = routes.classify_controlled(classification, target, preparation, design, drawing)
        mode = routes.review_mode(data, routes.image_hint(image, data))
        automatic = target == routes.TARGETS[0] and design == drawing == -1
        if (automatic and mode == "室内与庭院" and data.get("细分类型") == "手绘草图"
                and space.strip() and routes.has_mixed_strokes(image)):
            space = ("手绘草图先判断观察者位置。若侧墙和顶地面共同向远处收拢、房间内壁围绕观察者，即使只用几笔示意家具，也归室内。"
                     "若能看到独立建筑的外轮廓和落地点才归外观。忽略箭头和标注。" + space)
        questions = {"彩色室内": color, "黑白描边": ink, "室内与庭院": space,
                     "建筑视角": view, "独立模型视角": view, "体块空间": volume, "场地完成度": site}
        raw = classification if automatic else json.dumps(data, ensure_ascii=False)
        return ReviewInput(data, mode), questions.get(mode, ""), raw


def review_answer(mode, raw):
    if mode == "室内与庭院" and choice(raw, ("外观",)):
        return "建筑"
    if mode == "建筑视角":
        view = choice(raw, ("A", "B", "C"))
        if view:
            return {"A": "景观", "B": "鸟瞰", "C": "人视"}[view]
    valid = ("房间", "室内", "庭院", "建筑", "人视", "鸟瞰", "景观", "模", "线", "线稿", "模型", "照", "照片", "待建", "建成")
    return choice(raw, valid)


class ArcSceneReview(ArcNode):
    DESCRIPTION = "根据视觉模型的简短回答复核场景、视角和图像来源，并为建筑人视选择立面复核问题。"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "task": port("ARC_REVIEW", tip="场景分类节点输出的复核任务。"),
            "review": port(lazy=True, tip="视觉模型对复核问题的简短回答。"),
            "source": port(lazy=True, tip="图像来源判断，填写“实拍”或“表现图”。"),
            "garden": port(lazy=True, tip="建筑人视复核。回答“园门”时转为景观。"),
            "original": port("IMAGE", tip="用于分析开口与窗框分布的原始底图。"),
            "model_query": port(tip="判断模型立面完成度的提问。"),
            "sketch_query": port(tip="判断手绘立面实体与开口的提问。"),
            "frame_query": port(tip="判断密集线条是否构成连续窗框的提问。"),
        }}

    RETURN_TYPES = ("ARC_SCENE", "STRING", "STRING", "STRING", "STRING")
    RETURN_NAMES = ("场景", "复核说明", "初步分流", "细分类型", "立面复核问题")

    @staticmethod
    def garden_review(task, answer):
        return (task.mode == "建筑视角" and answer == "人视"
                and task.original.get("细分类型") != "手绘草图")

    def check_lazy_status(self, task, review=None, source=None, garden=None, **kwargs):
        if task.direct:
            return []
        if task.mode != "沿用初判" and review is None:
            return ["review"]
        answer = review_answer(task.mode, review)
        if self.garden_review(task, answer) and garden is None:
            return ["garden"]
        if source is None and routes.needs_source(task.original, task.mode, answer):
            return ["source"]
        return []

    def run(self, task, original, model_query, sketch_query, frame_query, review=None, source=None, garden=None):
        if task.direct:
            plan = routes.plan(task.original)._replace(clean=False, facade=False, task="", status=task.mode)
            scene = Scene(task.original, task.original, False, plan, direct=True)
            return scene, "原文直通 · 跳过复核与清稿", plan.status, plan.level, ""
        answer = review_answer(task.mode, review)
        if self.garden_review(task, answer) and choice(garden, ("园门",)):
            answer = "景观"
        actual, note, undone = routes.review(task.original, task.mode, answer, choice(source, ("实拍", "表现图")))
        plan = routes.plan(actual)
        if task.mode != "沿用初判":
            note = f"{task.mode} · {answer or '无有效短答'} → {note}"
        query = model_query
        repeated = False
        if plan.facade and plan.clean:
            repeated = routes.repeated_frames(original)
            if repeated:
                query = frame_query
                note += " · 复核成排窗框"
            elif plan.detail and model_query.strip() and routes.has_color_fills(original):
                note += " · 彩色平涂线稿复核模型立面"
            else:
                query = sketch_query
                note += " · 复核实体与开口"
        return Scene(task.original, actual, undone, plan, repeated), note, plan.status, plan.level, query


class ArcSketchInput(ArcNode):
    DESCRIPTION = "向清稿分支发送手绘底图、系统提示词和编辑任务。其他图像类型跳过该分支。"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"scene": port("ARC_SCENE"), "original": port("IMAGE"),
                             "sketch": port(tip="用于草图补形的系统提示词。"),
                             "linework": port(tip="用于清理精细线稿的系统提示词。")}}

    RETURN_TYPES = ("IMAGE", "STRING", "STRING")
    RETURN_NAMES = ("仅手绘", "清稿系统词", "本次任务")

    def run(self, scene, original, sketch, linework):
        p = scene.plan
        if not p.clean:
            # Block downstream cleanup outputs for non-sketch inputs.
            return (ExecutionBlocker(None),) * 3
        return original, (linework if p.detail else sketch), p.task


class ArcSketchRestore(ArcNode):
    DESCRIPTION = "草图直接采用补形结果。精细线稿对照清稿图局部修复原稿，保留主要轮廓和原图分辨率。"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"scene": port("ARC_SCENE"), "original": port("IMAGE"),
                             "generated": port("IMAGE", tip="外部图像编辑分支生成的清稿图。批量处理时可共用一张清稿图。")}}

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("清稿结果",)

    def run(self, scene, original, generated):
        return (restore_detail(original, generated, scene.plan.level, scene.plan.design),)


class ArcDesignImage(ArcNode):
    DESCRIPTION = "手绘场景使用清稿结果，其他场景直接传递原始底图。仅在需要清稿时请求对应图像。"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"scene": port("ARC_SCENE"), "original": port("IMAGE"), "cleaned": port("IMAGE", lazy=True)},
                "optional": {"survey": port(lazy=True, tip="与清稿图一起按需预览的清稿指令。")}}

    RETURN_TYPES = ("IMAGE", "IMAGE", "STRING")
    RETURN_NAMES = ("渲染底图", "清稿预览", "清稿指令预览")

    def check_lazy_status(self, scene, cleaned=None, **kw):
        if not scene.plan.clean:
            return []
        names = ["cleaned"] if cleaned is None else []
        if "survey" in kw and kw["survey"] is None:
            names.append("survey")
        return names

    def run(self, scene, original, cleaned=None, survey=None):
        if not scene.plan.clean:
            return original, ExecutionBlocker(None), ExecutionBlocker(None)
        return cleaned, cleaned, survey or ""


class ArcFacadeRoute(ArcNode):
    DESCRIPTION = "为场景选择提示词模板。建筑人视先判断立面完成度，建筑体块再区分单体和共用裙房的塔群。"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "scene": port("ARC_SCENE"),
            "facade": port(lazy=True, tip="基于原稿判断立面类型，接受建筑精模、建筑体块、DETAIL 或 MASS。"),
            "towers": port(lazy=True, tip="体块组合判断。楼群使用共用裙房模板，单体、双塔和其他使用常规模板。"),
        }}

    RETURN_TYPES = ("ARC_RENDER", "STRING")
    RETURN_NAMES = ("成图方案", "实际分流")

    @staticmethod
    def facade_type(answer):
        key = choice(answer, ("建筑体块", "建筑精模", "MASS", "DETAIL"))
        return {"MASS": "建筑体块", "DETAIL": "建筑精模"}.get(key, key)

    def check_lazy_status(self, scene, facade=None, towers=None):
        if scene.direct:
            return []
        if scene.plan.facade and facade is None:
            return ["facade"]
        if towers is None and routes.needs_tower(scene.data, self.facade_type(facade)):
            return ["towers"]
        return []

    def run(self, scene, facade=None, towers=None):
        if scene.direct:
            slot, _, _ = routes.resolve(scene.original, scene.data, "建筑精模")
            return RenderPlan(slot, 0, scene.data, direct=True), "原文直通 · 参考设置 · " + TEMPLATES[SLOTS[slot]]
        label = self.facade_type(facade)
        group = choice(towers, ("楼群", "单体", "双塔", "其他"))
        slot, ref, title = routes.resolve(scene.original, scene.data, label, group, scene.unfinished)
        return RenderPlan(slot, ref, scene.data, scene.frames, towers=group if slot == 1 else ""), title


TEMPLATES = {
    "architecture": "建筑精模", "massing": "建筑体块", "interior": "室内",
    "landscape": "景观", "aerial": "鸟瞰", "podium": "塔群共用裙房",
    "courtyard": "围合庭院", "photo": "实景照片", "built_garden": "已建景观",
    "unfinished_garden": "待建场地补植",
}
SLOTS = tuple(TEMPLATES)


class ArcDesignBrief(ArcNode):
    DESCRIPTION = "选取场景模板，按需加入参考屋顶或底图人物信息，并为文本生成节点整理系统提示词和用户要求。"

    @staticmethod
    def check_people(plan, people_mode):
        return (people_mode == controls.PEOPLE_MODES[0] and plan.slot in (0, 1, 2, 3, 5, 6)
                and plan.data.get("线稿类型") != "其他")

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "plan": port("ARC_RENDER"),
            "request": port(tip="用户希望优先实现的修改。留空时沿用场景模板。"),
            **{k: port(lazy=True, tip=f"{label}的系统提示词模板。") for k, label in TEMPLATES.items()},
            "roof": port(lazy=True, tip="参考图屋顶判断，填写“绿顶”或“无绿顶”。"),
            "figures": port(lazy=True, tip="人物检测置信度的 JSON 数组，顺序与 boxes 一致。"),
            "boxes": port(lazy=True, tip="人物检测框的 JSON 数组，每项为原图像素坐标 [左, 上, 右, 下]。"),
            "original": port("IMAGE", tip="人物检测所使用的原始底图。"),
            "people_mode": ("COMBO", {"options": list(controls.PEOPLE_MODES), "default": controls.PEOPLE_MODES[0],
                            "tooltip": "接输入控制的人物处理方式。未连接时可在此选择是否使用底图检测结果。"}),
        }}

    RETURN_TYPES = ("STRING", "STRING", "STRING")
    RETURN_NAMES = ("最终系统词", "用户要求", "人物复核")

    def check_lazy_status(self, plan, people_mode, **kwargs):
        names = [SLOTS[plan.slot]]
        if plan.reference_check == 1:
            names.append("roof")
        if self.check_people(plan, people_mode):
            names.extend(("figures", "boxes"))
        return [n for n in names if kwargs.get(n) is None]

    def people_hint(self, plan, request, people_mode, kwargs):
        if self.check_people(plan, people_mode):
            return figure_hint(kwargs.get("figures"), request, kwargs.get("boxes"), kwargs.get("original"))
        return ""

    @staticmethod
    def brief(plan, request, template, hint, roof):
        if plan.reference_check == 1:
            template = roof_prompt(template, choice(roof, ("绿顶", "无绿顶")))
        system, user = prepare(template, request, plan.slot, hint)
        return system, user, hint

    def run(self, plan, request, people_mode, **kwargs):
        hint = self.people_hint(plan, request, people_mode, kwargs)
        return self.brief(plan, request, kwargs[SLOTS[plan.slot]], hint, kwargs.get("roof"))


class ArcAdaptiveBrief(ArcDesignBrief):
    DESCRIPTION = "按场景读取模板和必要的视觉短答，统一反推、取样与绘图要求。可选输入留空时跳过对应复核。"
    GROUPS = ("architecture", "massing", "spaces", "spaces", "spaces", "massing",
              "spaces", "photos", "photos", "photos")

    @classmethod
    def INPUT_TYPES(cls):
        common = super().INPUT_TYPES()["required"]
        return {"required": {k: common[k] for k in ("plan", "request", "original", "people_mode")},
                "optional": {
                    **{k: port("ARC_TEMPLATES", lazy=True, tip=title) for k, title in (
                        ("architecture", "建筑精模模板组"), ("massing", "建筑体块模板组"),
                        ("spaces", "室内、景观与鸟瞰模板组"), ("photos", "实景照片模板组"))},
                    "sketch_notes": port("ARC_GUIDANCE", lazy=True, tip="手绘与线稿补充词组。"),
                    "street_notes": port("ARC_GUIDANCE", lazy=True, tip="街景与首层补充词组。"),
                    "survey": port(lazy=True, tip="底图清稿记录，仅用于手绘草图。"),
                    "gradient": port(lazy=True, tip="跨楼层色彩渐变判断，回答渐变或其他。"),
                    "street": port(lazy=True, tip="参考图地面配景，例如人有 车无 树有。"),
                    "night": port(lazy=True, tip="时段判断，回答夜景或其他。可用竖线追加近景人物观察，无明确近景人物填无。"),
                    **{k: common[k] for k in ("roof", "figures", "boxes")},
                    "curve": port(lazy=True, tip="仅在自动模型立面迁移时复核参考图的曲线与弧角，回答有或无。"),
                    "facade_survey": port(lazy=True, tip="整体迁移时一次判断立面曲线和取景范围，替代分开提问。"),
                }}

    RETURN_TYPES = ArcDesignBrief.RETURN_TYPES + ("ARC_STYLE", "STRING")
    RETURN_NAMES = ArcDesignBrief.RETURN_NAMES + ("参考策略", "选词说明")

    def check_lazy_status(self, plan, request, people_mode, **kw):
        if plan.direct:
            return []
        # Unconnected optional ports are absent. Connected lazy ports start as None.
        names = [self.GROUPS[plan.slot]]
        level = plan.data.get("细分类型") or "精细模型"
        if self.check_people(plan, people_mode):
            names.extend(("figures", "boxes"))
        if plan.reference_check == 1:
            names.append("roof")
        if plan.slot == 0 and not request.strip():
            names.append("night")
        if plan.slot in (1, 2, 4) and level in ("手绘草图", "精细线稿"):
            names.append("sketch_notes")
        if plan.slot == 2 and level == "手绘草图":
            names.append("survey")
        if plan.slot == 1:
            names.append("gradient")
            if not request.strip():
                names.append("street_notes")
            pending = [k for k in names if k in kw and kw[k] is None]
            if pending:
                return pending
            hint = self.people_hint(plan, request, people_mode, kw)
            if use_elevation(plan, kw.get("massing"), kw.get("gradient")):
                if request.strip() or hint.strip():
                    return []
                if "facade_survey" in kw and (kw["massing"].get("curved") or (kw.get("street_notes") or {}).get("site")):
                    return ["facade_survey"] if kw["facade_survey"] is None else []
                if (kw.get("street_notes") or {}).get("site"):
                    names.append("street")
                if kw["massing"].get("curved"):
                    names.append("curve")
                return [k for k in names if k in kw and kw[k] is None]
            plain = not is_gradient(kw.get("gradient"))
            if plain and level == "手绘草图" and not request.strip():
                names.append("survey")
            if ((plain and level == "精细模型") or
                    (level != "精细线稿" and not request.strip() and not hint.strip())):
                names.append("street")
        return [k for k in names if k in kw and kw[k] is None]

    def run(self, plan, request, people_mode, **kw):
        if plan.direct:
            return "", request, "", Style(plan.slot, SLOTS[plan.slot]), "原文直通 · 跳过反推"
        hint = self.people_hint(plan, request, people_mode, kw)
        group = self.GROUPS[plan.slot]
        template, style = select(
            plan, SLOTS[plan.slot], kw.get(group) or {}, request, hint,
            survey=kw.get("survey"), gradient=kw.get("gradient"), street=kw.get("street"),
            night=kw.get("night"), sketch_notes=kw.get("sketch_notes"), street_notes=kw.get("street_notes"),
            curve=kw.get("curve"), facade_survey=kw.get("facade_survey"))
        # Scope each observation to its source, before the two-image prompt is composed.
        light, separator, _ = (kw.get("night") or "").partition("|")
        if (plan.slot == 0 and style.template == "architecture" and not request.strip() and not hint
                and plan.data.get("线稿类型") == "SU模型线稿" and plan.data.get("细分类型") == "精细模型"
                and separator and light.strip() == "其他"):
            near = style.nearby
            if near:
                template += (
                    "\n参考图2中已经独立确认的近景人物与环境如下。先把这条观察写到绘图词开头，再按上文交代主体。"
                    "必须按原位置、尺度、动作保留这些可见人物和脚下的真实空间层次。排除参考图主楼的要求只针对建筑，"
                    "不能排除户外人物。保留底图明确的道路边界，让近处的示意空地承接参考图前景。\n" + near
                )
            if flat_midtones(kw.get("original")):
                template += (
                    "\n核实图1外墙转角两侧受光。仅有明暗变化的背阴面沿用相邻墙面原材质，连续平整，"
                    "只保留底图已有的开口、分缝和明确的材料分界。不得凭阴影另设饰面或增加竖向条纹。"
                )
        result = self.brief(plan, request, template, hint, kw.get("roof"))
        label = {"night": "夜景", "frames": "成排窗框", "gradient": "渐变立面",
                 "openings": "已有开口", "elevation": "模型立面整体迁移"}.get(style.template, "常规")
        parts = [TEMPLATES[SLOTS[plan.slot]], label]
        if style.curved:
            parts.append("曲面轮廓")
        if (style.template == "elevation" and plan.towers == "双塔" and not request.strip()
                and kw[group].get("curved_shared" if style.curved else "elevation_shared")):
            parts.append("双塔共用模数")
        if plan.data.get("线稿类型") == "手绘线稿":
            parts.append(plan.data["细分类型"])
        if request.strip():
            parts.append("人工要求优先")
        if hint:
            parts.append("底图人物")
        parts.append("局部取样" if style.crop else "完整参考")
        note = " · ".join(parts)
        return (*result, style, note)


class ArcReferenceViews(ArcNode):
    DESCRIPTION = "分别准备视觉分析和采样参考。结构相似度只调整采样参考长边，手动值优先。"

    @classmethod
    def INPUT_TYPES(cls):
        def edge(default):
            return ("INT", {"default": default, "min": 64, "max": 8192, "step": 8})
        return {"required": {
            "base": port("IMAGE", tip="需要匹配宽高的渲染底图。"),
            "reference": port("IMAGE", tip="原始参考图。调色时直接使用该原图。"),
            "vision": (["自动", "原图", "等比补黑边"],),
            "sampling": (["自动", "原图", "中上部取样"],),
            "detail_edge": edge(448), "massing_edge": edge(768), "default_edge": edge(1024),
        }, "optional": {
            "style": port("ARC_STYLE", tip="未连接时，自动模式保留原图和通用长边。"),
            "manual_edge": ("INT", {"default": -1, "min": -1, "max": 8192, "step": 1,
                                    "tooltip": "-1 按预设或相似度自动处理。其余数值统一指定长边，下限 128。"}),
            "similarity_control": ("BOOLEAN", {"default": False,
                                    "tooltip": "按底图与原始参考图的结构相似度调整采样长边。关闭时沿用场景预设。"}),
            "medium_threshold": ("FLOAT", {"default": 0.55, "min": 0.0, "max": 1.0, "step": 0.01,
                                           "tooltip": "达到中档阈值时，预设长边减半并对齐到 16。"}),
            "high_threshold": ("FLOAT", {"default": 0.80, "min": 0.0, "max": 1.0, "step": 0.01,
                                         "tooltip": "达到高档阈值时，预设长边缩至四分之一并对齐到 16。"}),
            "selection": port(tip="可接入选词说明，与相似度和实际长边一起预览。"),
        }}

    RETURN_TYPES = ("IMAGE", "IMAGE", "INT", "FLOAT", "STRING", "STRING", "IMAGE")
    RETURN_NAMES = ("反推参考", "采样参考", "采样参考长边", "相似度", "相似档位", "执行说明", "采样底图")

    def run(self, base, reference, vision, sampling, detail_edge, massing_edge, default_edge, style=None,
            manual_edge=-1, similarity_control=False, medium_threshold=0.55, high_threshold=0.80, selection=""):
        slot = style.slot if style else None
        preset = {0: detail_edge, 1: massing_edge}.get(slot, default_edge)
        pad = bool(style and style.pad) if vision == "自动" else vision == "等比补黑边"
        crop = bool(style and style.crop) if sampling == "自动" else sampling == "中上部取样"
        score = -1.0
        if manual_edge > -1:
            edge, level = max(128, manual_edge), "手动"
            note = f"手动长边 {edge} px"
        elif similarity_control:
            score = similarity.score(base, reference)
            edge, level = controls.scaled_edge(preset, score, medium_threshold, high_threshold)
            note = f"相似度 {score:.3f}（{level}） · {preset} → {edge} px"
        else:
            edge, level = preset, "关闭"
            note = f"相似度关闭 · 预设 {edge} px"
        analysis, sample = prepare_reference(base, reference, pad, crop, edge)
        if sampling != "自动":
            note += f" · 手动取样范围 {sampling}"
        elif crop and style.local_material and manual_edge < 0 and edge >= 256:
            # Keep facade detail without a second building silhouette. The downstream
            # resize still targets the chosen edge, independent of this field of view.
            width = edge // 2
            start = (edge - width) // 2
            sample = sample[:, start:start + width, start:start + width, :]
            note += " · 手绘体块局部材质取样"
        render_base = base
        if slot == 1 and getattr(style, "curved", False) and style.inline_softening:
            render_base = curved_massing_base(base)
            note += " · 白模转角柔化" if render_base is not base else " · 沿用原底图"
        note = "\n".join(x for x in (selection, note) if x)
        return analysis, sample, edge, score, level, note, render_base


class ArcMassingEdges(ArcNode):
    DESCRIPTION = "只处理送入采样器的曲面体块白模。单独调节柔化时，识别、选词和双图反推可继续使用缓存。"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "base": port("IMAGE", tip="接渲染底图选择的原始输出。"),
            "style": port("ARC_STYLE", tip="接自适应选词的参考策略。"),
            "softening": port("FLOAT", tip="接输入控制的体块边缘柔化。0 为关闭，最大 0.5。"),
        }, "optional": {"selection": port(tip="可接双路参考图的执行说明。")}}

    RETURN_TYPES = ("IMAGE", "STRING")
    RETURN_NAMES = ("采样底图", "执行说明")

    def run(self, base, style, softening, selection=""):
        if style.slot != 1 or not style.curved:
            return base, selection
        amount = max(0.0, min(.5, softening))
        image = curved_massing_base(base, amount)
        if not amount:
            status = "保形高 · 不柔化"
        elif image is base:
            status = "底图保护 · 沿用原底图"
        else:
            status = f"白模边缘柔化 {amount:g}"
        return image, " · ".join(x for x in (selection, status) if x)


def resolve_framing(steps, framing, plan, original, request):
    if framing >= 0:
        return framing
    if (plan is not None and plan.slot == 0 and plan.data.get("线稿类型") == "SU模型线稿"
            and plan.data.get("细分类型") == "精细模型" and not (request or "").strip()
            and isolated_facade(original)):
        # Skip one initial interval of KSampler's int(steps / denoise) schedule.
        return {8: .88, 12: .92, 16: .94}.get(steps, 1.0)
    return 1.0


class ArcRenderPrompt(ArcNode):
    DESCRIPTION = "输出实际绘图词、调色和末次降噪强度。原文直通时跳过生成与文本修正。"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "plan": port("ARC_RENDER"),
            "generated": port(lazy=True, tip="文本生成节点输出的绘图提示词。仅开启优化时读取。"),
            "original": port("IMAGE", tip="用于判断构图、视域和线条的原始底图。"),
            "reference": port("IMAGE", tip="提供色彩、光照和材质信息的风格参考图。"),
            "ceiling": port(lazy=True, tip="室内体块使用的参考顶棚描述。没有可见顶棚时填写 NONE。"),
            "request": port(tip="与场景模板节点共用的用户原始要求。"),
            "figures": port(tip="场景模板节点输出的“人物复核”文本。"),
        }, "optional": {
            "style": port("ARC_STYLE", tip="接入自适应选词的参考策略，按原稿和参考证据补充绘图词。"),
            "manual_color_strength": ("FLOAT", {"default": -1.0, "min": -1.0, "max": 1.0, "step": 0.01,
                                               "tooltip": "-1 使用自动调色。0 关闭颜色校正，1 为完整校正。"}),
            "scene_refinement": ("BOOLEAN", {"default": False, "label_on": "开启", "label_off": "关闭",
                                             "tooltip": "根据场景与已有描述局部修正绘图词。填写人工要求时跳过。"}),
            "steps": port("INT", tip="与末次采样器共用输入控制的步数。"),
            "framing": port("FLOAT", tip="接输入控制的构图保护设定。自动时根据场景和步数计算，手动时直接生效。"),
        }}

    RETURN_TYPES = ("STRING", "FLOAT", "FLOAT")
    RETURN_NAMES = ("实际绘图词", "调色强度", "末次降噪强度")

    def check_lazy_status(self, plan, ceiling=None, **kwargs):
        if plan.direct:
            return []
        names = ["generated"] if "generated" in kwargs and kwargs["generated"] is None else []
        if plan.reference_check == 2 and ceiling is None:
            names.append("ceiling")
        return names

    def run(self, plan, generated, original, reference, request, figures, ceiling=None, style=None,
            manual_color_strength=-1.0, scene_refinement=False, steps=12, framing=1.0):
        denoise = resolve_framing(steps, framing, plan, original, request)
        if plan.direct:
            mix = automatic_mix(plan.data, reference)
            return request, controls.color_strength(mix, manual_color_strength), denoise
        text, mix = finish_prompt(generated, plan.slot, plan.data, original, reference,
                                  ceiling or "", request, figures, refine=scene_refinement,
                                  elevation=style is not None and style.template == "elevation")
        text = finalize(text, plan.slot, plan.data, request, figures)
        if plan.slot in (3, 6):
            text = guide_instruction(original, plan.data, request, text) + text
        if style is not None:
            if style.slot != plan.slot:
                raise ValueError("请将参考策略与成图方案接到同一个场景分支。")
            text = style.complete(text)
        if scene_refinement and not (request or "").strip():
            text = refine_scene(text, plan.slot, plan.data, original, ceiling, style)
        return text, controls.color_strength(mix, manual_color_strength), denoise


class ArcRenderQuality(ArcNode):
    DEPRECATED = True
    DESCRIPTION = "输出采样步数。可为两侧开阔的建筑精模提供轻量构图保护，需接入底图潜空间。"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"quality": (["正式出图 · 16 步", "快速预览 · 12 步"],
                                         {"tooltip": "切换采样步数，图像尺寸由下游节点设置。"})},
                "optional": {
                    "plan": port("ARC_RENDER", tip="最终成图方案，仅建筑精模参与构图判断。"),
                    "original": port("IMAGE", tip="与采样底图对应的原稿，用于判断主体边缘和两侧留白。"),
                    "request": port(tip="接入用户原始要求。手动编辑时跳过自动构图调整。"),
                    "protect_framing": ("BOOLEAN", {"default": False,
                        "tooltip": "使用底图编码的潜空间时，可接到 KSampler 的 denoise。其余情况输出 1。"}),
                }}
    RETURN_TYPES = ("INT", "FLOAT")
    RETURN_NAMES = ("末次采样步数", "末次降噪强度")

    def run(self, quality, plan=None, original=None, request="", protect_framing=False):
        steps = 12 if quality == "快速预览 · 12 步" else 16
        return steps, resolve_framing(steps, -1.0 if protect_framing else 1.0, plan, original, request)


NODES = {
    ArcInputControl: "输入控制",
    ArcDesignInput: "场景分类", ArcSceneReview: "场景复核",
    ArcSketchInput: "手绘清稿任务", ArcSketchRestore: "线稿细节保护",
    ArcDesignImage: "渲染底图选择", ArcFacadeRoute: "场景与立面分流",
    ArcDesignBrief: "场景模板与用户要求", ArcRenderPrompt: "绘图提示词与调色",
    ArcRenderQuality: "采样步数",
    ArcAdaptiveBrief: "自适应选词与参考策略", ArcReferenceViews: "双路参考图", ArcMassingEdges: "体块边缘处理",
    **PRESETS,
}
NODE_CLASS_MAPPINGS = {cls.__name__: cls for cls in NODES}
NODE_DISPLAY_NAME_MAPPINGS = {cls.__name__: "Arc · " + name for cls, name in NODES.items()}

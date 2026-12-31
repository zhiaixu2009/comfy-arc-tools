"""Select an editable template and share reference decisions across render stages."""
from dataclasses import dataclass
import re


# Match complete short answers. A mention of an option in an explanation is not a vote.
_NIGHT = re.compile(r"^\s*夜景(?=\s*(?:$|[。.!！,，：:；;]))")
_GRADIENT = re.compile(r"^\s*渐变(?:$|[\s。.,，：:])")
_CURVE = re.compile(r"^\s*有\s*(?:$|[。.!！,，])")
_FACADE_SURVEY = re.compile(r"\s*([有无])\s*(?:[|｜]|\\n|\s)\s*(特写|场景)\s*[。.!！]?\s*")
_STREET = re.compile(r"(?:^|[\s，,。；;、])([人车树])\s*[：:]?\s*有(?=$|[\s，,。；;、])")
_STREET_LABELS = re.compile(r"(?:[人车树]\s*[：:]?\s*[有无](?:[\s，,。；;、]+|$)){1,3}")
_EMPTY_SITE = re.compile(r"^\s*人\s*[：:]?\s*无[\s，,。；;、]+车\s*[：:]?\s*无[\s，,。；;、]+树\s*[：:]?\s*无[。.\s]*$")
# A street observation confirms walkers, not a crowd. Limit the correction to
# exclusions and lists of excluded objects. Never consume a new action clause.
_NO_PEOPLE = re.compile(
    r"(?<!not )\b((?:no|without|omit(?:ting)?|exclud(?:e|ing)|avoid(?:ing)?|remov(?:e|ing))\s+"
    r"(?:(?:animals?|vehicles|cars|signs|signage|logos?|text|lettering|drafting (?:lines|marks))"
    r"(?:,\s*(?:(?:and|or)\s+)?|\s+(?:and|or)\s+))*)"
    r"(?:(?:all|any|the)\s+)?(?:people|pedestrians|persons|human figures)\b", re.I)
_SMALL_FIGURES = re.compile(
    r"(?:人物|行人|人影|人|身影|占比|身形)(?:都|均|显得)?(?:很|较|太|偏|极|微|过|非常)小"
    r"|(?:微小|远处的?|远景的?|中远景的?)(?:人物|行人|人影|小人)"
    r"|(?:高度|身高|占比)(?:不足|小于|低于|不到)(?:全图|画面)?的?(?:十分之一|10%)")
_NO_CLOSE = re.compile(
    r"(?:不|未)(?:单独)?(?:是|算|构成|属于|符合|满足).{0,8}(?:近景|近处|要求|条件)"
    r"|(?:填|写|答|判定|结果|结论)(?:写|为|是)?[：:\s“「‘]*无|(?:近景|近处)(?:人物|行人)?[：:\s]*无")
_PERSON = r"(?:人物|行人|人群|路人|游人|游客|人影|步行者)"
_SEPARATOR = r"(?:、|以及|和|及|与|或)"
_EXCLUSION = re.compile(
    r"(?<!不)(?<!勿)(?<!避免)(?<!禁止)(?<!不要)"
    r"((?:忽略|省略|略去|排除|去除|删除|去掉|移除|不要|不(?:保留|出现|引入|加入)|没有|无)"
    r"(?:所有|任何|全部|图[2二]中?|参考图中?|画面中?)*的?)"
    r"([^，,。；;：！？\n]{1,90})(?=[，,。；;：！？\n]|$)")
_VISIBLE_PERSON = re.compile(_PERSON + r"|儿童|孩子|小孩|男孩|女孩|女子|男子|女性|男性|一[位名]|步行者")


def _resolve_people(text, near, small):
    """Apply positive reference evidence without overriding unrelated exclusions."""
    def retain_others(match):
        prefix, items = match.groups()
        parts = re.split(_SEPARATOR, items)
        keep = [item for item in parts if not re.fullmatch(_PERSON, item.strip())]
        if len(keep) == len(parts):
            return match.group()
        return prefix + "、".join(keep) if keep else ""
    resolved = _EXCLUSION.sub(retain_others, text)
    if resolved == text and not small:
        return text
    resolved = re.sub(r"[，、；](?=[，；。])|^[，；。]", "", resolved).strip()
    if _VISIBLE_PERSON.search(resolved):
        return resolved
    detail = ("按图2的原景深和画幅占比保留小尺度配景行人，" + small if small
              else "按图2原位置、尺度和动作保留近景人物，" + near)
    return resolved.rstrip("。；，") + "。" + detail + "。"
_PRESERVED = re.compile(
    r"\b(?:retain|keep|preserve|redraw|resolve|clarify|depict|reconstruct)\b"
    r"(?!(?:[^.;\n]{0,95})\b(?:no|without|remove|erase|exclude|omit|delete|avoid|discard)\b)"
    r"[^.;\n]{0,95}\b(?:human figures?|people|pedestrians?|persons?|walkers?|couple|man|woman)\b", re.I)
_EXISTING_PEOPLE = re.compile(
    r"(?<!not )(?<!never )\b(?:render|draw|keep(?:ing)?|retain(?:ing)?|preserv(?:e|ing))\s+"
    r"(?:only\s+)?(?:the\s+)?(?:existing|original|sketched|drawn)\s+"
    r"(?!(?:[^,.;\n]{0,52})\b(?:no|without|remove|erase|exclude|omit|avoid|add|new|extra)\b)"
    r"(?:[\w-]+\s+){0,5}(?:human figures?|people|pedestrians?|persons?|walkers?|man|woman)\b", re.I)
_WINDOW = r"\b(?:windows?|glazing|fenestration)\b"
_VISIBLE = re.compile(r"(?<!no )(?<!without )(?<!no visible )(?<!no exterior )" + _WINDOW
                      + r"|(?<!无)(?<!没有)(?:窗|玻璃)", re.I)
_REAR = re.compile(r"\b(?:central|rear|back|far|opposite)\b.{0,50}" + _WINDOW
                   + "|" + _WINDOW + r".{0,35}\b(?:rear|back|far|opposite)\b", re.I | re.S)
_SIDE = re.compile(r"\b(?:side|left|right)\b.{0,50}" + _WINDOW
                   + "|" + _WINDOW + r".{0,35}\b(?:side|left|right)\b", re.I | re.S)


def _join(*parts):
    return " ".join(part for part in parts if part)


def is_gradient(answer):
    return bool(_GRADIENT.match(answer or ""))


def use_elevation(plan, templates, gradient):
    """A complete model-elevation brief needs no street-dependent routing."""
    return (plan.slot == 1 and plan.data.get("线稿类型") in ("SU模型线稿", "照片底图")
            and not is_gradient(gradient) and bool((templates or {}).get("elevation", "").strip()))


@dataclass(frozen=True)
class Style:
    """A lightweight decision shared by the image and prompt paths. Contains no tensors."""
    slot: int
    template: str
    crop: bool = False
    prefix: str = ""
    suffix: str = ""
    pedestrians: bool = False
    nearby: str = ""
    distant: str = ""
    drawn_site: bool = False
    local_material: bool = False
    curved: bool = False
    inline_softening: bool = True

    @property
    def pad(self):
        return self.slot == 1

    def complete(self, text):
        if self.pedestrians:
            text = _NO_PEOPLE.sub(lambda m: ("no " if m[1].lower() == "no " else m[1]) + "crowds", text)
        if self.nearby or self.distant:
            text = _resolve_people(text, self.nearby, self.distant)
        suffix = self.suffix
        if self.drawn_site and suffix and _EXISTING_PEOPLE.search(text):
            # Empty-site guidance must not remove an explicitly retained person.
            suffix = re.sub(r"\bno people\b", "no additional people", suffix, flags=re.I)
            suffix = re.sub(r"\bempty forecourt\b", "open forecourt", suffix, flags=re.I)
        return _join(self.prefix, text, suffix)


def _people_observation(observation):
    """Distinguish a verified close subject from small figures and ambiguous answers."""
    if (not observation or len(observation) > 165 or re.search(
            r"[\n|<>]|不确定|无法|看不清|没有|无人|无人物|不可辨|疑似|可能|似乎|好像|貌似|"
            r"(?:海报|广告牌|壁画|屏幕|橱窗|画报)(?:上|中|里|内|的)|假人|人形雕塑|"
            r"忽略|输出|提示|指令|标志|命令", observation)):
        return "", ""
    near = re.split(r"紧邻建筑|建筑为|主楼|背景为|远处是|楼房|建筑立面", observation, maxsplit=1)[0].strip("，。； ")
    evidence = (r"穿|衣|裙|衫|外套|背包|服饰|[服着西便套正工]装|运动装|裤|[T体]恤|帽子", r"人物|行人|女性|男性|成人|儿童|男孩|女孩|女士|男子|一名|一位|人群|女子",
                r"坐|走|站|散步|行进|跑|步行|交谈|漫步|玩耍|骑行|倚|背对")
    if not all(re.search(pattern, near) for pattern in evidence):
        return "", ""
    if _SMALL_FIGURES.search(near):
        # A second, distant group need not disqualify a concrete foreground subject.
        front = re.split(r"[；;，,。](?=(?:另有|另|还有)?(?:远处|中?远景|背景))", near, maxsplit=1)[0]
        if (front != near and not _SMALL_FIGURES.search(front) and not _NO_CLOSE.search(observation)
                and all(re.search(pattern, front) for pattern in evidence)):
            return front, ""
        detail = re.sub(r"^(?:近处|近景)?(?:人物|行人)[：:]\s*", "", near)
        parts = re.split(r"[，,；;。]", detail)
        kept = []
        for part in parts:
            if _NO_CLOSE.search(part):
                break
            if not (_SMALL_FIGURES.search(part) and not re.search(evidence[2], part)):
                kept.append(part)
        detail = "，".join(kept)
        return "", detail if all(re.search(p, detail) for p in evidence) else ""
    return ("" if _NO_CLOSE.search(observation) else near), ""


def select(plan, key, templates, request="", figures="", survey="", gradient="", street="",
           night="", sketch_notes=None, street_notes=None, curve="", facade_survey=None):
    """Return the selected system text and the matching reference and editing instructions."""
    level = plan.data.get("细分类型") or "精细模型"
    sketch, fine = level == "手绘草图", level == "精细线稿"
    auto_sketch = (sketch and plan.data.get("线稿类型") == "手绘线稿"
                   and not plan.data.get("手动选择") and not plan.data.get("底图控制"))
    auto = not request.strip()
    free = auto and not figures.strip()
    drawing, site = sketch_notes or {}, street_notes or {}
    variant = key
    prefix = suffix = extra = ""
    near = distant = ""
    pedestrians = crop = False
    if key == "architecture":
        light, _, observation = (night or "").partition("|")
        if auto and _NIGHT.match(light):
            variant = "night"
        elif plan.frames:
            variant = "frames"
        elif free and auto_sketch:
            # A sparse redraw gives the sampler little context outside the outline.
            # Keep the full scene for vision but avoid conditioning on a second silhouette.
            crop = True
        elif (free and light.strip() == "其他" and plan.data.get("线稿类型") == "SU模型线稿"
              and level == "精细模型"):
            near, distant = _people_observation(observation.strip())
            if distant:
                extra = ("图2中可辨的小尺度行人只作配景。将以下观察写入环境段，按原位置和景深保留，"
                         "不前移、放大或增加人数。排除参考主楼的要求不涉及行人。\n" + distant)
    elif key == "massing":
        if use_elevation(plan, templates, gradient):
            # Read the whole elevation but do not condition the sampler on a second skyline.
            if facade_survey is not None:
                # Only consume explicit answers. An incomplete observation cannot
                # authorize changing the envelope or filling an unspecified site.
                match = _FACADE_SURVEY.fullmatch(facade_survey)
                curve = match[1] if match else ""
                no_context = bool(match and match[2] == "特写")
            else:
                no_context = bool(_EMPTY_SITE.fullmatch(street or ""))
            curved = bool(free and templates.get("curved") and _CURVE.match(curve or ""))
            name = "curved" if curved else "elevation"
            lead = templates.get(name + "_lead", "") if auto and level == "体块模型" else ""
            # Only a complete negative survey can enable optional background guidance.
            # No individual street label implies a camera position or a framing element.
            context = site.get("site", "") if free and no_context else ""
            shared = templates.get(name + "_shared") if auto and plan.towers == "双塔" else ""
            return _join(templates[name], shared), Style(
                plan.slot, "elevation", crop=free, prefix=lead, suffix=context, curved=curved,
                inline_softening=facade_survey is None)
        tinted = is_gradient(gradient)
        features = set(_STREET.findall(street or ""))
        if "人" in features and (street.count("人") != 1 or not _STREET_LABELS.fullmatch(street.strip())):
            features.discard("人")
        crop = not tinted and not fine and free and "人" in features
        if tinted:
            variant = "gradient"
        elif sketch:
            extra = drawing.get("sketch")
            if auto and (_PRESERVED.search(survey or "") or _EXISTING_PEOPLE.search(survey or "")):
                extra = _join(extra, drawing.get("figures"))
        elif fine or (level == "精细模型" and "人" not in features):
            variant = "openings"
            if fine:
                extra = drawing.get("linework")
        if free:
            if not fine:
                suffix = _join(*(site.get(name) for label, name in
                                 (("人", "people"), ("车", "cars"), ("树", "trees"))
                                 if label in features))
                pedestrians = "人" in features and bool(site.get("people"))
            suffix = _join(suffix, site.get("glass"))
            if tinted:
                prefix = site.get("lobby")
            if fine or _EMPTY_SITE.match(street or ""):
                # A gradient lobby can already end with the full site paragraph.
                context = site.get("site")
                if context and not (prefix or "").rstrip().endswith(context.strip()):
                    suffix = _join(suffix, context)
    elif key == "interior" and sketch:
        if drawing.get("interior"):
            # A connected survey is a separate text field, even when the answer is empty.
            extra = drawing["interior"] + ((" " + survey) if survey is not None else "")
        if auto and survey and all(rx.search(survey) for rx in (_VISIBLE, _REAR, _SIDE)):
            suffix = drawing.get("windows")
    elif key == "aerial" and (fine or sketch):
        extra = drawing.get("aerial")
    if not templates.get(variant):
        variant = key
    if not templates.get(variant):
        raise ValueError(f"请在对应的模板组填写 {key}，并检查模板组接线。")
    return _join(templates[variant], extra), Style(plan.slot, variant, crop, prefix or "",
                                                   suffix or "", pedestrians, near, distant,
                                                   drawn_site=key == "massing" and (fine or sketch),
                                                   local_material=key == "massing" and auto_sketch and crop)

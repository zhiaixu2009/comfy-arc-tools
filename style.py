"""Select an editable template and share reference decisions across render stages."""
from dataclasses import dataclass
import re


# Match complete short answers. A mention of an option in an explanation is not a vote.
_NIGHT = re.compile(r"^\s*夜景(?=\s*(?:$|[。.!！,，：:；;]))")
_GRADIENT = re.compile(r"^\s*渐变(?:$|[\s。.,，：:])")
_STREET = re.compile(r"(?:^|[\s，,。；;、])([人车树])\s*[：:]?\s*有(?=$|[\s，,。；;、])")
_EMPTY_SITE = re.compile(r"^\s*人\s*[：:]?\s*无[\s，,。；;、]+车\s*[：:]?\s*无[\s，,。；;、]+树\s*[：:]?\s*无[。.\s]*$")
_NO_PEOPLE = re.compile(r"\bno (?:people|pedestrians|persons|human figures)\b", re.I)
_PRESERVED = re.compile(
    r"\b(?:retain|keep|preserve|redraw|resolve|clarify|depict|reconstruct)\b"
    r"(?!(?:[^.;\n]{0,95})\b(?:no|without|remove|erase|exclude|omit|delete|avoid|discard)\b)"
    r"[^.;\n]{0,95}\b(?:human figures?|people|pedestrians?|persons?|walkers?|couple|man|woman)\b", re.I)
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


@dataclass(frozen=True)
class Style:
    """A lightweight decision shared by the image and prompt paths. Contains no tensors."""
    slot: int
    template: str
    crop: bool = False
    prefix: str = ""
    suffix: str = ""
    pedestrians: bool = False

    @property
    def pad(self):
        return self.slot == 1

    def complete(self, text):
        if self.pedestrians:
            text = _NO_PEOPLE.sub("no crowds", text)
        return _join(self.prefix, text, self.suffix)


def select(plan, key, templates, request="", figures="", survey="", gradient="", street="",
           night="", sketch_notes=None, street_notes=None):
    """Return the selected system text and the matching reference and editing instructions."""
    level = plan.data.get("细分类型") or "精细模型"
    sketch, fine = level == "手绘草图", level == "精细线稿"
    auto = not request.strip()
    free = auto and not figures.strip()
    drawing, site = sketch_notes or {}, street_notes or {}
    variant = key
    prefix = suffix = extra = ""
    pedestrians = crop = False
    if key == "architecture":
        if auto and _NIGHT.match(night or ""):
            variant = "night"
        elif plan.frames:
            variant = "frames"
    elif key == "massing":
        tinted = is_gradient(gradient)
        features = set(_STREET.findall(street or ""))
        crop = not tinted and not fine and free and "人" in features
        if tinted:
            variant = "gradient"
        elif sketch:
            extra = drawing.get("sketch")
            if auto and _PRESERVED.search(survey or ""):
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
            if fine or _EMPTY_SITE.match(street or ""):
                suffix = _join(suffix, site.get("site"))
            if tinted:
                prefix = site.get("lobby")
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
                                                   suffix or "", pedestrians)

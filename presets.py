"""Editable text groups for design questions, templates and prompt additions."""


class _TextGroup:
    CATEGORY = "arc-tools / 文本分组"
    FUNCTION = "run"
    OPTIONAL = {}

    @classmethod
    def _ports(cls, fields):
        return {
            key: ("STRING", {
                "default": "", "multiline": True, "dynamicPrompts": False,
                "placeholder": label,
                "tooltip": f"填写或连接{label}的{cls.KIND}。保留原文和换行。",
            }) for key, label in fields.items()
        }

    @classmethod
    def INPUT_TYPES(cls):
        inputs = {"required": cls._ports(cls.FIELDS)}
        if cls.OPTIONAL:
            inputs["optional"] = cls._ports(cls.OPTIONAL)
        return inputs

    def run(self, **kw):
        return ({key: kw.get(key, "") for key in self.FIELDS},)


class _Questions(_TextGroup):
    KIND = "复核问题"
    DESCRIPTION = "集中编辑复核问题。每个输出按名称传递对应的问题原文，可分别连接到视觉模型。"

    def __init_subclass__(cls):
        super().__init_subclass__()
        cls.QUESTIONS = {**cls.FIELDS, **cls.OPTIONAL}
        cls.RETURN_TYPES = ("STRING",) * len(cls.QUESTIONS)
        cls.RETURN_NAMES = tuple(cls.QUESTIONS.values())

    def run(self, **kw):
        return tuple(kw.get(key, "") for key in self.QUESTIONS)


class _Templates(_TextGroup):
    KIND = "系统提示词"
    DESCRIPTION = "将同类场景的系统提示词打包，供下游节点按场景选用。"
    RETURN_TYPES = ("ARC_TEMPLATES",)
    RETURN_NAMES = ("系统词模板组",)


class _Guidance(_TextGroup):
    KIND = "补充提示词"
    DESCRIPTION = "将可选补充提示词打包，供下游节点按需取用。留空可省略对应的补充内容。"
    RETURN_TYPES = ("ARC_GUIDANCE",)
    RETURN_NAMES = ("补充词组",)


class ArcSceneQuestions(_Questions):
    FIELDS = {
        "color": "彩色底图来源", "ink": "黑白描边与排线", "space": "室内、庭院与外观",
        "view": "人视与鸟瞰", "volume": "体块空间与视角", "site": "场地完成度",
    }


class ArcFacadeQuestions(_Questions):
    FIELDS = {
        "model_query": "模型立面完成度", "sketch_query": "线稿实体与开口", "frame_query": "成组窗框与构件",
        "towers": "塔群与共用裙房", "source": "实拍与表现图", "garden": "园门与园林构架",
    }


class ArcReferenceQuestions(_Questions):
    OPTIONAL = {"curve": "立面曲线与弧角"}
    FIELDS = {
        "gradient": "立面跨层渐变", "street": "街景人车树", "night": "夜间照明",
        "roof": "屋顶绿化", "ceiling": "室内顶棚构造",
    }


class ArcArchitectureTemplates(_Templates):
    FIELDS = {"architecture": "建筑精模", "night": "精模夜景", "frames": "成排窗框与玻璃"}


class ArcMassingTemplates(_Templates):
    FIELDS = {
        "massing": "建筑体块", "openings": "既有开口与立面节奏",
        "gradient": "跨层渐变表皮", "podium": "塔群共用裙房",
    }

    @classmethod
    def INPUT_TYPES(cls):
        inputs = super().INPUT_TYPES()
        inputs["optional"] = {
            name: ("STRING", {"default": "", "multiline": True, "dynamicPrompts": False,
                              "placeholder": label, "tooltip": tip})
            for name, label, tip in (
                ("elevation", "模型立面整体迁移", "填写后由这段系统词统一描述模型体块的立面与环境，跳过固定人车树补词。留空沿用原模板选择。"),
                ("elevation_lead", "空白体块绘图前缀", "整体迁移时直接置于绘图词前。仅用于体块模型，有人工要求时跳过。"),
                ("elevation_shared", "双塔共用立面模数", "可选的双塔立面系统词补充。复用体块组合判断，单体与楼群不使用。"),
                ("curved", "曲面轮廓迁移", "已填写模型立面整体迁移、有明确曲线依据且无人工要求或底图人物约束时，改用此模板。"),
                ("curved_lead", "曲面体块绘图前缀", "仅用于选中曲面模板的空白体块，留空则不加前缀。"),
                ("curved_shared", "双塔曲面衔接", "仅在双塔选中曲面模板时追加到系统词，留空则不追加。"),
            )
        }
        return inputs

    def run(self, elevation="", elevation_lead="", elevation_shared="",
            curved="", curved_lead="", curved_shared="", **kw):
        templates, = super().run(**kw)
        for name, text, lead, shared in (("elevation", elevation, elevation_lead, elevation_shared),
                                         ("curved", curved, curved_lead, curved_shared)):
            if not (text and text.strip()):
                continue
            templates[name] = text
            if lead and lead.strip():
                templates[name + "_lead"] = lead.strip()
            if shared and shared.strip():
                templates[name + "_shared"] = shared.strip()
        return (templates,)


class ArcSpaceTemplates(_Templates):
    FIELDS = {"interior": "室内", "landscape": "景观", "courtyard": "围合庭院", "aerial": "鸟瞰"}


class ArcPhotoTemplates(_Templates):
    FIELDS = {"photo": "实景照片", "built_garden": "已建景观", "unfinished_garden": "待建场地补植"}


class ArcSketchGuidance(_Guidance):
    FIELDS = {
        "linework": "精细线稿配景", "sketch": "草图场地补全", "figures": "原稿人物恢复",
        "interior": "室内开口与侧窗", "aerial": "鸟瞰屋面与内院", "windows": "连续窗外视野",
    }


class ArcStreetGuidance(_Guidance):
    FIELDS = {
        "people": "街景行人", "cars": "场地边缘车辆", "trees": "树冠与透射光",
        "glass": "首层玻璃与室内景深", "site": "铺装、阴影与远景", "lobby": "渐变立面入口与灯光",
    }


PRESETS = {
    ArcSceneQuestions: "场景复核问题", ArcFacadeQuestions: "立面与场所复核问题",
    ArcReferenceQuestions: "参考图复核问题",
    ArcArchitectureTemplates: "建筑精模模板", ArcMassingTemplates: "建筑体块模板",
    ArcSpaceTemplates: "室内、景观与鸟瞰模板", ArcPhotoTemplates: "实景照片模板",
    ArcSketchGuidance: "手绘与线稿补充词", ArcStreetGuidance: "街景与首层补充词",
}

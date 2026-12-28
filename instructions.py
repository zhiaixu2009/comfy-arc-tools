"""General prompt composition. All decisions are based on image evidence or user inputs."""
import json
import math
import re

_REMOVE = re.compile(
    r"无人(?:物|场景|空镜|$)|(?:不要|不需要|删除|移除|去除|去掉|清除|不出现|避免|不保留|禁止|无)(?:出现|生成|所有|全部|任何|画面中|图中|原有|多余的|的|\s)*(?:人(?!造|工|行道|性)|行人|路人|游客|顾客|访客)|空无一人|清空人群|"
    r"\b(?:empty of people|unoccupied|(?:remove|erase|no|without)\s+(?:all\s+|any\s+)?(?:people|persons?|figures?|pedestrians?|humans?))\b", re.I)


def figure_hint(answer, request, boxes=None, image=None):
    if _REMOVE.search(str(request or "")):
        return ""
    reply = str(answer or "").strip(" \t\r\n。,.\"“”")
    if boxes is None or image is None:
        return "原稿有人 · 原位重建" if re.match(r"^有人(?:[。 ，,；：.]|$)", reply) else ""
    try:
        scores, coords = json.loads(reply), json.loads(boxes)
    except (TypeError, ValueError):
        return ""
    if not isinstance(scores, list) or not isinstance(coords, list):
        return ""
    h, w = image.shape[1:3]
    visible = []
    for confidence, box in zip(scores, coords):
        if not isinstance(box, list) or len(box) != 4:
            continue
        if not all(isinstance(x, (int, float)) and math.isfinite(x) for x in [confidence, *box]):
            continue
        x1, y1, x2, y2 = box
        height = min(y2, h) - max(y1, 0)
        width = min(x2, w) - max(x1, 0)
        # A distant dot cannot supply a reliable pose. Let normal entourage rules handle it.
        if confidence < .45 or height < h * .08 or width <= 0 or width > height * 1.65:
            continue
        x, y = (x1+x2)/(2*w), (y1+y2)/(2*h)
        if any(abs(x-px) < width/w*.33 and abs(y-py) < height/h*.33 for px, py in visible):
            continue
        visible.append((x, y))
    if not visible:
        return ""
    positions = "、".join(f"({x:.0%},{y:.0%})" for x,y in sorted(visible))
    return f"原稿有人 · 原位重建 {len(visible)} 人 · 中心 {positions}"


def prepare(template, request, index, figures):
    request = (request or "").strip()
    if figures and "中心" in figures and index in (0, 1, 5):
        template += (
            "\n原稿有明确人物占位。检测到" + figures.split("原位重建 ")[-1] +
            "，坐标从左上角起，先横后纵。核对原图服装、朝向和动作，描述确切人数、位置和身旁物件，"
            "只把这些人原位重画成自然真人。省略坐标、参考图人物、疑似动物和其他无关形状，余下通行面连续空旷。"
        )
    elif figures:
        template += (
            "\n图1本身有人物标记。仔细看近中景所有明确的站姿、坐姿、背影和遮挡，逐个写进最终指令，尤其不要漏掉半身坐者。"
            "锁定建筑和家具，不锁定人形外边线。原位生成自然人像，描述人与其身旁物件的空间关系，不沿用人偶、剪影和排线。"
            "只写图1确有的人，不从参考补人。"
        )
    if not request:
        return template, ""
    scope = ("只改变用户点名的内容。若只改变光照或环境，保持机位、屋面、实墙、所有门窗的形状大小与位置，在原有洞口内表现灯光。"
             if index == 0 else "只改变用户明确要求的内容，其余结构、陈设、植被及环境细节按原任务完整保留。")
    priority = ("用户本次明确要求优先于模板默认值、参考图和底图原状。先具体落实对象、数量、位置、色彩、时段和增删要求，省略与之冲突的描述。"
                + scope + "仅输出最终绘图指令。")
    return template + "\n\n" + priority, request + "\n请完整落实以上要求，同时按系统词补全其他部分。"


_PEOPLE = (
    "Photograph the people already marked in image 1. Redraw each entire person from scratch, "
    "including the head, face in its actual direction, hair, hands, legs and shoes. Replace every blank "
    "cutout or ink silhouette with a candid, anatomically complete real person, natural skin tones and "
    "different everyday clothes in muted colors. Keep each person's position, scale, gesture and occlusion. "
    "Seat each sitter naturally on the existing support, feet grounded, cast contact shadows. "
    "Reconstruct any partly hidden figures behind the furniture. Do not trace a placeholder outline. "
    "Add nobody to empty areas. Keep the architectural geometry fixed. "
)


def finalize(text, index, scene, request, figures):
    if figures and not _REMOVE.search(request or ""):
        if "中心" in figures and index in (0, 1, 5):
            number = figures.split("原位重建 ")[-1].split()[0]
            count = "one person" if number == "1" else number + " people"
            extent = "" if request else " The scene contains only " + count + "."
            text = ("Rebuild the marked human figures as real people in an architectural photograph." +
                    extent + " Preserve their height and pose. Give each natural skin, hair, everyday "
                    "clothing, anatomically complete limbs and feet grounded with contact shadows. "
                    "Keep the rest of the circulation surfaces clear and continuous. " + text)
        else:
            text = _PEOPLE + text
    if scene.get("线稿类型") == "手绘线稿" and index != 4 and not request:
        text += (" Resolve drafting aids as plain finished surfaces. Discard stray ink, perspective guides "
                 "and hatching. Follow real construction edges only, with continuous materials across cast shadows.")
    return text

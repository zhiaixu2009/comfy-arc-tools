"""Image and prompt processing for Arc Tools.

The public functions operate on ComfyUI RGB images (BHWC tensors, 0..1) and
the selected rendering recipe. No graph traversal or model loading happens
here. The drawing and reference have different roles and are never swapped.
"""

import re

import cv2
import numpy as np
import torch


# Template positions selected by the scene review.
_DETAIL, _MASSING, _INTERIOR, _LANDSCAPE, _AERIAL = range(5)


def _kernel(rows, cols=None):
    return np.ones((rows, rows if cols is None else cols), dtype=np.uint8)


def _rgb8(image):
    return (image[..., :3].detach().cpu().float().numpy() * 255).round().clip(0, 255).astype(np.uint8)


def _sample(image, rows, cols):
    """Downsample before moving from the torch device to the CPU."""
    h, w = image.shape[1:3]
    return image[0, ::max(1, h // rows), ::max(1, w // cols), :3].detach().cpu().float().numpy()


def _erasure_mask(gray, guide):
    """Accept only dark, local ink strokes missing from a neighborhood of the edit."""
    h, w = gray.shape
    radius = max(2, round(max(w, h) / 600))
    near = cv2.erode(guide, _kernel(2 * radius + 1))
    paper = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, _kernel(6 * radius + 1))
    ink = cv2.subtract(paper, gray)
    candidate = (cv2.subtract(near, gray) > 38) & (ink > 28) & (near > 145)
    if not candidate.any():
        return None

    # Ignore faint hatching and paper texture. A connected patch must have
    # at least three genuinely dark pixels before it can remove anything.
    count, labels = cv2.connectedComponents(candidate.astype(np.uint8))
    dark = (ink > 58) & (gray < 168)
    valid = np.bincount(labels[dark], minlength=count) >= 3
    valid[0] = False
    if not valid.any():
        return None
    mask = valid[labels]
    del labels

    # Remove a short, mostly erased pen mark completely, including its ends.
    count, strokes, boxes, _ = cv2.connectedComponentsWithStats((ink > 25).astype(np.uint8))
    votes = np.bincount(strokes[mask], minlength=count)
    short = boxes[:, 2:4].max(axis=1) <= min(w, h) * 0.06
    finish = short & (votes > boxes[:, 4] * 0.4)
    finish[0] = False
    mask |= finish[strokes]
    del strokes
    mask = cv2.dilate(mask.astype(np.uint8), _kernel(3))
    mask[ink < 8] = 0

    # Restore large connected edits (tree trunks, long members, facade grids).
    pad = 12 * radius
    expanded = cv2.dilate(mask, _kernel(pad + 1))
    _, regions, bounds, _ = cv2.connectedComponentsWithStats(expanded)
    local = bounds[:, 2:4].max(axis=1) <= 0.12 * min(w, h) + pad
    mask[~local[regions]] = 0
    return mask if mask.any() else None


def _soften_guides(rgb):
    """Suppress long, faint fans of construction lines on white sketch foregrounds."""
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    if min(h, w) < 240 or np.mean(gray > 230) < .78:
        return rgb
    y0 = int(.60*h)
    field = gray[y0:]
    lines = cv2.HoughLinesP((field < 208).astype(np.uint8), 1, np.pi/360,
                            threshold=max(18,int(.035*h)), minLineLength=.07*h,
                            maxLineGap=max(3,int(.012*h)))
    if lines is None:
        return rgb
    mask = np.zeros_like(field)
    slopes = []
    for x, y, u, v in lines[:,0]:
        if abs(v-y) < .04*h or max(y,v) < .14*h:
            continue
        if min(y,v) > .20*h:
            continue
        slopes.append(np.arctan((u-x)/(v-y)))
        cv2.line(mask, (x,y), (u,v), 255, max(5,round(.024*h)))
    if len(slopes) < 10 or np.ptp(slopes) < .6:
        return rgb
    # Keep dark edges, feet, seat outlines and dense vegetation; fade only isolated strokes.
    dark = cv2.dilate((cv2.blur((field < 86).astype(np.float32),(5,5))>.25).astype(np.uint8),_kernel(9))
    density = cv2.blur((field<204).astype(np.float32),(15,15))
    remove = ((mask>0)&(field<244)&(dark==0)&(density<.31))
    if remove.mean() > .08 or np.mean(field > 230) < .70:
        return rgb
    out = rgb.copy()
    out[y0:][remove] = np.median(rgb[y0:][field > 230], axis=0).astype(np.uint8)
    return out


def guide_instruction(original, scene, request, text):
    """Do not turn a fan of light perspective guides on paving into rails."""
    if (request or scene.get("线稿类型") != "手绘线稿" or scene.get("细分类型") != "精细线稿"
            or not _has(r"\b(?:circulation|pavement|paved|paving|walkway|plaza|terrace|promenade)\b", text)):
        return ""
    source = _rgb8(original[0])
    if _soften_guides(source) is source:
        return ""
    edit = ("Finish the full width of the foreground circulation area as a single uninterrupted expanse "
            "of smooth, clean paving, with a subtle mineral texture and soft dappled tree shadows. "
            "Erase all the long black perspective lines, rails, stripes, trenches and stains across the paving. "
            "Keep only real step edges and planters. ")
    if _has(r"\b(?:walking|crossing pedestrian|striding)\b", text):
        edit += "Keep every walking figure upright and moving along the path with a natural full stride and both feet visible. "
    return edit


def _soften_ground(rgb):
    """Fade repeated symbols on paper without blurring vertical construction lines."""
    h, w = rgb.shape[:2]
    tile = rgb[h // 2:]
    gray = cv2.cvtColor(tile, cv2.COLOR_RGB2GRAY)
    chroma = np.ptp(tile, axis=2)
    if (gray > 225).mean() < 0.58 or (chroma > 25).mean() > 0.18:
        return rgb
    density = cv2.blur((gray < 207).astype(np.float32), (11, 5))
    edges = np.abs(np.diff(gray.astype(np.float32), axis=1, prepend=0)) > 36
    texture = cv2.blur(edges.astype(np.float32), (11, 5))
    candidate = (density > 0.49) & (texture > 0.36) & (chroma < 22)
    mask = cv2.morphologyEx(candidate.astype(np.uint8), cv2.MORPH_CLOSE, _kernel(3, 10))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, _kernel(3, 16))
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    _, y, width, height, area = stats.T
    accept = ((y >= h * 0.20) & (width >= w * 0.08) & (width >= height * 4)
              & (height <= h * 0.065) & (area >= 0.52 * width * height))
    accept[0] = False
    if np.count_nonzero(accept) < 2:
        return rgb
    picked = accept[labels].astype(np.uint8)
    if picked.mean() > 0.05:
        return rgb
    vertical = cv2.morphologyEx((gray < 165).astype(np.uint8), cv2.MORPH_OPEN, _kernel(10, 1))
    patch = cv2.dilate(picked, _kernel(4, 5))
    patch[cv2.dilate(vertical, _kernel(3)) > 0] = 0
    alpha = cv2.GaussianBlur(patch.astype(np.float32), (5, 5), 1.0)[..., None] * 0.92
    tile[:] = np.rint(tile * (1 - alpha) + 250 * alpha).astype(np.uint8)
    return rgb


def restore_detail(original, generated, level, scene):
    """Use the new drawing directly for a rough sketch; protect fine lines otherwise.

    Retain the original resolution, precision, device and any alpha channel.
    Process every image in a batch and permit a single shared guide.
    """
    if level != "精细线稿":
        return generated
    if any(t.ndim != 4 or t.shape[-1] < 3 for t in (original, generated)):
        raise ValueError("Arc Tools 清稿需要 [批量, 高, 宽, RGB] 图像")
    if generated.shape[0] not in (1, original.shape[0]):
        raise ValueError("清稿批量须与原稿一致，或提供一张共用清稿")
    h, w = original.shape[1:3]
    result = None
    for i, frame in enumerate(original):
        base = _rgb8(frame)
        guide = _rgb8(generated[i if generated.shape[0] > 1 else 0])
        if guide.shape[:2] != (h, w):
            guide = cv2.resize(guide, (w, h), interpolation=cv2.INTER_CUBIC)
        mask = _erasure_mask(cv2.cvtColor(base, cv2.COLOR_RGB2GRAY), cv2.cvtColor(guide, cv2.COLOR_RGB2GRAY))
        if mask is None and scene != "景观":
            continue
        repaired = base.copy() if mask is None else cv2.inpaint(base, mask, 3, cv2.INPAINT_TELEA)
        if scene == "景观":
            repaired = _soften_guides(_soften_ground(repaired))
        changed = np.any(base != repaired, axis=-1)
        if changed.any():
            if result is None:
                result = original.clone()
            selected = torch.from_numpy(changed).to(original.device)
            pixels = torch.from_numpy(repaired[changed]).to(device=original.device, dtype=original.dtype)
            result[i, ..., :3][selected] = pixels / 255.0
    return original if result is None else result


def roof_prompt(template, answer):
    """Choose only the applicable roof instructions, preserving any custom template."""
    head, present, body = template.partition("【参考可见绿顶】")
    planted, absent, body = body.partition("【参考未见绿顶】")
    ordinary, shared, tail = body.partition("【共用】")
    if not (present and absent and shared):
        return template
    green = str(answer).strip(' 。.\r\n\t“”"') == "绿顶"
    return head + (planted if green else ordinary) + tail


def _has(pattern, text):
    return re.search(pattern, text, flags=re.IGNORECASE) is not None


def _replace(text, pattern, replacement):
    return re.sub(pattern, replacement, text, flags=re.IGNORECASE)


def _photo_mix(reference):
    """Reduce global color transfer when one saturated material dominates the reference."""
    rgb = _sample(reference, 160, 160)
    r, g, b = rgb.transpose(2, 0, 1)
    strong = np.ptp(rgb, axis=2) > np.maximum(0.10, rgb.max(axis=2) * 0.25)
    hue = np.arctan2(1.73205 * (g - b), 2 * r - g - b)
    coverage = abs(np.mean(strong * np.exp(1j * hue)))
    return float(0.5 - 0.46 * np.clip((coverage - 0.35) / 0.4, 0.0, 1.0))


def _is_air_band(grid):
    """Only allow an air strip supported by the top of the base, never by the reference."""
    if grid.shape[0] < 34 or grid.shape[1] < 2:
        return False
    top = grid[:3]
    r, g, b = top.mean(axis=(0, 1))
    return (b > 0.76 and g > 0.52 and b - g > 0.04 and b - r > 0.11
            and top.std(axis=(0, 1)).max() < 0.055
            and np.abs(grid[33:44] - [r, g, b]).mean() > 0.12)


def _clipped_terrain(grid):
    edge = (np.abs(grid - grid[:3].mean(axis=(0, 1))).max(axis=2) > 0.09).argmax(axis=0)
    x = np.arange(len(edge))
    residual = np.polyval(np.polyfit(x, edge, 1), x) - edge
    return np.mean(np.abs(residual) < 1.5) > 0.76 and np.count_nonzero(residual > 2) >= 2


def _blank_edge(grid):
    kernel = _kernel(3)
    flat = (cv2.dilate(grid, kernel) - cv2.erode(grid, kernel)).max(2) < 0.045
    blank = flat & (grid.min(2) > 0.68) & (np.ptp(grid, axis=-1) < 0.055)
    stats = cv2.connectedComponentsWithStats(blank.astype(np.uint8))[2][1:]
    columns = blank.shape[1]
    return any(area > 0.012 * blank.size and width < columns * 0.85
               and (x < 3 or x + width > columns - 3 or y < 4)
               for x, y, width, _, area in stats)


def _conceptual_roofs(reference):
    """Look for multiple pale-rimmed horizontal green planes instead of individual trees."""
    image = _sample(reference, 640, 810)
    r, g, b = image.transpose(2, 0, 1)
    mask = ((g > 0.41) & (g > r * 0.96) & (g > b + 0.15) & (r > b + 0.07)).astype(np.uint8)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    pale = (np.min(image, axis=2) > 0.63) & (np.ptp(image, axis=2) < 0.18)
    votes = 0
    for i, (x, y, w, h, area) in enumerate(stats[1:], 1):
        if area < mask.size * 0.00038 or w < h * 1.25 or h < 4 or area < 0.38 * w * h:
            continue
        zone = np.s_[max(0, y-3):y+h+3, max(0, x-3):x+w+3]
        obj = (labels[zone] == i).astype(np.uint8)
        rim = cv2.dilate(obj, _kernel(5)) > obj
        if rim.any() and np.mean(pale[zone][rim]) > 0.48:
            votes += 1
            if votes >= 2:
                return True
    return False


# Restrict substitutions to lexical objects; do not alter skylights or skybridges.
_AERIAL_TERMS = (
    (r"\bwith no sky,\s*", "with no "),
    (r"\bskyless\b", "aerial"),
    (r"\bskyline(s)?\b", "building cluster"),
    (r"\bsky[- ](?:light|illumination|lighting)\b", "ambient daylight"),
    (r"\bhorizon (?:height|position|placement)\b", "upper crop"),
    (r"\b(?:cloud[- ]filtered|cloudy)\b", "diffuse"),
    (r"\b(?:sky|skies|clouds?)[- ]reflections?\b", "environmental reflections"),
)
_OUT_OF_FRAME = (
    (r"\b(?:saturated |bright |clear |pale )?(?:blue[- ]|grey[- ]|gray[- ])*(?:sky|skies)(?: color| tone)?\b", "cool ambient fill light"),
    (r"\b(?:cloud cover|cloud layers?|clouds?)\b", "diffuse illumination"),
    (r"\b(?:low |distant )?(?:blue )?(?:mountain range|mountains?|hilltops?)(?: beyond the outer edge)?\b", "layered treetops at the crop"),
    (r"\b(?:pale |hazy )*horizons?\b", "farthest visible ground"),
)


def _aerial_view(raw, grid, has_band):
    text = raw.strip()
    for pattern, replacement in _AERIAL_TERMS:
        text = _replace(text, pattern, replacement)
    outside = _has(r"\b(?:sky|skies|clouds?|horizons?|mountains?|hilltops?)\b", text)
    for pattern, replacement in _OUT_OF_FRAME:
        text = _replace(text, pattern, replacement)
    view = ""
    if has_band:
        roads = _has(r"\b(?:roads?|highways?|streets?|routes?|motorways?|avenues?)\b", text)
        if roads and _clipped_terrain(grid):
            view = ("Keep a narrow pale blue strip at the very top. Continue distant wooded terrain and fine street grids underneath "
                    "and well beyond every road tip. All routes recede into connected land in pale atmospheric haze. ")
            text = _replace(text, r"\b(?:long )?elevated roads\b", "arterial roads on solid terrain")
            text += " Blend the far site boundary seamlessly into descending woodland and tiny urban blocks with a soft luminous transition."
        else:
            view = "Keep the original strip of pale blue open air above the far edge of the terrain, at precisely its original height and angle. "
    elif outside or _has(r"\bno sky\b", raw):
        view = ("Full-frame downward aerial view. Roads, rooftops and treetops extend beyond the top crop, "
                "with continuous ground detail reaching all four corners. ")
    return view, text


def _aerial_roofs(text, raw, gray_share, reference):
    green = _has(r"\b(?:green (?:planted )?roof|planted (?:green )?roof|roof garden)", text)
    mass = _has(r"\b(?:blank|white|plain|schematic|unarticulated)\s+(?:massing|blocks?|volumes?|masses)\b", text)
    tall = _has(r"\b(?:high[- ]rise|tower|skyscraper)s?\b", text)
    designed = _has(r"\b(?:existing|original|retain|preserve|keep)\s+(?:the |all )?(?:planted |green |vegetated )(?:roof|terrace)|\b(?:existing|original) roof(?:top)? gardens?", text)
    if not mass or designed:
        return text, green
    if (not green and not tall and gray_share > 0.82
            and not _has(r"\b(?:pitched|gabled|tile|metal|industrial|sawtooth|sloping) roofs?\b", raw)):
        green = _conceptual_roofs(reference)
    if green and tall:
        text = _replace(
            text,
            r"\b(?:smooth |luminous |spring-green |green |planted |vegetated )+(?:roof(?:top)? (?:planes?|gardens?)|roof(?:top)?s?)\b(?! edges?)(?: (?:framed by|edged with|with) (?:slim |pale |metal |narrow )*(?:parapets|coping))?",
            "pale mineral roofs with fine metal coping",
        )
        text += (" Finish tall building crowns in light silver roof panels and pale concrete with precise parapets and small screened service cores."
                 " Retain planting only within existing garden outlines on lower terraces. Keep the tree canopy on the streets below.")
    elif green:
        text = _replace(text, r"\b(?:roof seams,? and )?(?:restrained |subtle )?(?:green (?:planted )?roof planting|green (?:planted )?roofs?)\b",
                        "smooth luminous fresh-green roof planes with narrow white parapets")
        text += (" Give the plain flat blocks continuous spring-green planted roofs with crisp slim white edges. "
                 "Preserve courtyards, roof openings and all designed equipment. Detail the sidewalks, street trees, parking stalls and cars individually. "
                 "Keep nearby textures sharp as distant blocks recede through soft luminous air.")
    return text, green


def _aerial_ground(text, raw, grid):
    park = _has(r"\b(?:(?:central|landscaped|urban|public|waterfront|riverside|linear|lakeside|existing|the|a) (?:[\w-]+ ){0,2}(?<!car )(?<!business )(?<!office )(?<!industrial )(?<!retail )park|parkland|park grounds|park paths|public gardens?)\b", raw)
    if park and _has(r"\b(?:lawns?|ponds?|waterways?|watercourses?|channels?|meandering paths?|winding (?:\w+ )?paths?)\b", raw):
        text += (" Within the park, cluster mature broadleaf trees of varied heights on the planted islands and along the paths, "
                 "with smaller flowering trees and low understory at their feet. Alternate sunlit lawn openings and pools of dappled shade. "
                 "Keep every path, view corridor and water outline fully legible.")
    if not _has(r"\b(?:paved (?:lots?|forecourts?|aprons?)|expansive paving|broad paved (?:areas?|plazas?))\b", raw):
        return text
    front = grid[3 * len(grid) // 4:]
    brightness = front.mean(axis=2)
    gray = (np.ptp(front, axis=-1) < 0.035) & (brightness > 0.23) & (brightness < 0.58)
    lots = gray.mean() > 0.32 and _has(r"\b(?:foreground|surrounding|adjacent) paved lots?\b", raw)
    if lots or _has(r"\b(?:massing|neighboring (?:urban |city )?(?:fabric|blocks|buildings)|surrounding (?:blocks|buildings)|foreground (?:blocks|and background blocks))\b", raw):
        text = _replace(text, r"\bcontinuous asphalt streets and muted urban paving\b", "street trees, sidewalks and detailed neighboring blocks")
        text += (" Keep the large plain neighboring blocks as buildings at their existing heights. "
                 "Resolve broad gray roof slabs into quiet metal seams, slim parapets, small vents and cast shadows. "
                 "A line of full tree crowns screens the bases of these blocks.")
    return text + (" Articulate the foreground paving with scaled stone joints, kerbs and a shaded pedestrian strip. "
                   "At the edges of the existing hardscape place a rhythm of mature street trees in recessed planting beds, "
                   "low shrubs and fine cast shadows between neighboring buildings. Keep the center, driveways and doorways open. "
                   "Preserve subtle surface texture even on the brightest walls.")


def _luminance(reference):
    return _sample(reference, 96, 128) @ [0.2126, 0.7152, 0.0722]


def _aerial_light(text, raw, reference):
    direction = re.search(r"\b(?:sun(?:light)?|light|glow|highlights?)\b[^,.;]{0,40}?\b(?:upper|top)[- ](left|right)\b", raw, re.I)
    if not (direction and _has(r"\b(?:late[- ]afternoon|golden hour|low[- ]angle sun|long (?:\w+ )?shadows)\b", text)
            and not _has(r"\b(?:night|dusk|overcast|blue[- ]hour)\b", text)):
        return text
    side = direction[1].lower()
    y = _luminance(reference)
    if side == "right":
        y = y[:, ::-1]
    h, w = max(1, y.shape[0] // 4), max(1, y.shape[1] // 4)
    corner = y[:h, :w].mean()
    if corner <= y[:h, -w:].mean() + 0.14 or corner <= y.mean() + 0.16:
        return text
    text = _replace(text, r"\bsoft directional sunlight\b", "low raking sunlight")
    text = _replace(text, r"\bsubtle reflections\b", "clear reflections of warm light and cool shade")
    return text + (f" Low sun just outside the upper {side} edge grazes the scene. A restrained amber glow catches the glass, "
                   "roof rims and translucent leaves on the sunward side. Long cool shadows reveal the terrain and the facade relief. "
                   "Distant context recedes in luminous translucent layers only around the light source. "
                   "Keep precise detail in the shaded glazing, planting, roads and foreground.")


def _aerial_prompt(raw, original, reference, auto_detail, refine=False):
    grid = _sample(original, 100, 160)
    has_band = _is_air_band(grid)
    view, text = _aerial_view(raw, grid, has_band)
    gray_share = np.mean(np.ptp(grid, axis=-1) < 0.045)
    if gray_share > 0.92 and not _has(r"\b(?:river|canal|waterfront|pond|lake|waterway|shoreline)\b", text):
        text += " Complete the surrounding land on every side with continuous tree-lined city blocks, paved sidewalks and planted urban plots up to the frame edges."
    text, green = _aerial_roofs(text, raw, gray_share, reference)
    if _has(r"\b(?:sketch|drawing|annotations?|drafting)\b", text):
        text += " Render all former drawing margins as adjoining landscape, replacing every annotation with unmarked material."
    if _has(r"\bnight(?:time)?\b", text):
        y = _luminance(reference)
        if np.median(y) > 0.48 and np.percentile(y, 75) > 0.67 and np.mean(y < 0.12) < 0.12:
            text = _replace(text, r"\bat night\b", "in daylight")
            text = _replace(text, r"\b(?:night(?:time)?|blue[- ]hour)\b", "daylight")
    if not green and _has(r"\b(?:neighboring|surrounding|schematic|peripheral|distant) (?:urban |city )?(?:blocks|buildings|masses|development)\b", text):
        text += (" Resolve neighboring facades and roof edges into real materials. Separate the foreground crowns with intricate foliage and grounded shadows. "
                 "Keep the glass clear with soft reflections and visible shaded interiors. Veil only the farthest blocks in luminous air.")
    if _has(r"\b(?:mist|misty|fog|hazy)\b", text):
        text += " Keep the near and middle distance crisp. Let only the outermost background volumes soften into translucent layers of light."
    text = _aerial_ground(text, raw, grid)
    text = _aerial_light(text, raw, reference)
    if (auto_detail and not has_band
            and _has(r"\b(?:rivers?|canals?|lakes?|waterways?)\b", raw)):
        # A mapped body of water needs both a text cue and a flat blue fill.
        red, green, blue = grid.transpose(2, 0, 1)
        fill = (blue - red > .13) & (blue - green > .04)
        flat = np.max(abs(grid[:-1, :-1] - grid[1:, 1:]), axis=2) < .015
        mapped = flat.size and np.mean(fill[:-1, :-1] & flat) > .005
        if mapped and _has(r"\briver\b", raw) and np.mean(grid.min(2) > .89) > .25 and np.mean(fill) < .1:
            view += ("Plant a broad continuous forest with dense leafy canopy across the blank white parcels in the foreground, "
                     "from the near frame edge right up to the blue river. Trees fill each space between the roads. "
                     "Place the roads on dry land with tree-lined edges and retain the original bridge. "
                     "Keep each narrow river within its original blue strip, framed by densely wooded banks. ")
        elif mapped:
            if (refine and np.mean(fill) > .10 and _has(r"\blakes?\b", raw)
                    and _has(r"\b(?:daylight|sunlight|afternoon|morning|sunlit)\b", raw)
                    and not _has(r"\b(?:night\w*|dusk|evening|twilight|blue[- ]hour|moonlight|sunset)\b", raw)):
                # Correct an explicit dark fill locally, without lifting the whole exposure.
                water = r"\b(?:deep|dark) blue(?:[- ]green)? water\b(?: with (?:subtle tonal variation and |restrained )?reflections)?"
                if _has(water, text) and not _has(r"\b(?:avoid|without|no|not|never)\b[^.;]{0,40}" + water, raw):
                    islands = _has(r"\bislands?\b", raw) and not _has(r"\b(?:no|without|remove|avoid)\b[^.;]{0,32}\bislands?\b", raw)
                    text = _replace(text, water, "a luminous silver-blue surface reflecting soft daylight in fine directional ripples, "
                                    "lighter across open water and darker along the " + ("island edges" if islands else "shoreline"))
                    if (_has(r"\b(?:parks?|grass|lawns?|meadows?)\b", raw)
                            and _has(r"\b(?:late[- ]afternoon|low[- ]angle|long shadows)\b", raw)):
                        view += ("A textured mosaic of meadow grasses and clusters of trees with long shadows "
                                 "defines the open bank right up to the foreground. ")
            view += ("Photograph solid landscaped land on BOTH banks. Cover all unbuilt white and pale green "
                     "plots between the roads with dense textured groves and sunlit grass, extending all the way "
                     "to the near corners. Each road sits on solid land with trees touching both shoulders. "
                     "Keep water strictly within the original blue shapes. Follow the exact shoreline with "
                     "a distinct fringe of trees, reflecting the ambient light in ripples inside that edge. ")
    if (auto_detail and not has_band and _has(r"\b(?:plots|parcels|outlying land|empty outer blocks|blank peripheral areas)\b", raw)
            and _blank_edge(grid)):
        text = _replace(text, r"\b(?:pale|white|blank|empty|featureless|unmodeled) ((?:outer |surrounding |peripheral )?(?:plots|parcels))\b",
                        r"tree-lined \1 filled with small neighborhood blocks")
        view += ("Complete the blank peripheral parcels beyond the boundary streets with detailed tree-lined city blocks, "
                 "small groups of low roofs among dense canopies and fine access lanes, extending right out of frame. "
                 "Keep these background neighborhoods subdued. Preserve the designed site, plazas, road alignments, water and park boundaries exactly. ")
    return view + text


def _photo_prompt(text, index):
    # Dedicated site-photo templates already include their own lighting instructions.
    if index == _DETAIL:
        return ("以建筑实景摄影重新布光，保留原有构图、建筑与铺地边界。消除模型痕迹，空白处自然延续后方真实材质。"
                "景物固有色只用于对应物体，天空与浅色材质忠实反映环境光。让局部受光的主体和有层次的前景阴影形成明暗纵深，铺装有微小粗糙度和自然色差，植物有错落冠幅、真实枝干和透光叶缘，草叶长短疏密自然。"
                + text + " 清除飞鸟和绘制痕迹。")
    if index == _LANDSCAPE:
        return ("Finish this site as a mature, thoughtfully planted landscape. Preserve the original terrain, shore and paths while replacing bare disturbed ground and unfinished planting with richly layered, natural vegetation in the planting style of the second image. Carry that treatment into the middle distance. " + text)
    return text


def _interior_prompt(text, unfinished, ceiling):
    if unfinished:
        roof = str(ceiling or "").strip()
        if not roof or roof.upper().startswith("NONE"):
            return text
        text = _replace(text, r"\b(?:a |one )?smooth (?:white )?plaster (?:ceiling|plane)\b", "finished ceiling")
        return ("Complete this enclosed interior. Across the entire unfinished overhead span, fit the following reference ceiling to the original wall heads and column tops, retaining its true perspective and rhythm. "
                + roof + " Preserve the clear height and all other geometry. " + text)
    return ("Use directional photographic exposure, with substantially darker shadow faces turned away from the main light, never uniformly front-lit. Light grazes edges and top surfaces while near vertical faces fall into deep soft graduated shade with visible texture. Shadow extends away from the source across the floor. "
            + text + " Match the practical light accents in image 2 by switching on selected existing local lights in image 1. Soft light spills just below their shades onto nearby surfaces, without lifting ambient shadows. Keep the view through glass clear with detail outside. Completely erase all viewport gizmos, axes, UI and side borders.")


def resolve_ink(text):
    """In a hatched elevation a tonal boundary is not a joint or a new opening."""
    if not re.search(r"\b(?:hatched|cross[- ]?hatch\w*)\b",text,re.I):
        return text
    if not re.search(r"\b(?:diagonal|sloping|slanted)\s+(?:boundar\w+|division\w*|seam\w*|material\s+transition\w*)\b",text,re.I):
        return text
    instruction = ("Use vertical and horizontal joinery on the facade. Across drawn shadow areas, "
                   "continue one rectangular system of repeating openings with straight heads and sills. "
                   "Use staggered open and closed bays with deep glass reveals and uninterrupted vertical screens. "
                   "Represent shaded triangles with cast light only. Keep all structural roof slopes and braces. ")
    return instruction + re.sub(r"[^.!?]*\b(?:diagonal|sloping|slanted)\s+(?:boundar\w+|division\w*|seam\w*|material\s+transition\w*)\b[^.!?]*[.!?]?", " ",text,flags=re.I)


def _protect_window(text):
    """Prevent an opaque finish on a recognised window, without changing frame materials."""
    pane = (r"\b(glazing|windows?)\s+(?:is filled with|are filled with|carries|carry|"
            r"is clad in|are clad in|is finished in|are finished in)\s+"
            r"(?:(?!glass|transparent|clear)\w+[- ]+){0,5}"
            r"(?:(?:stone|concrete|plaster|timber)(?: panels?)?|opaque panels?|panels?)\b")
    return re.sub(pane, r"\1 with clear glass and a gently exposed, legible view outside", text, flags=re.I)


def _correct_interior(text, raw):
    if (_has(r"\b(?:atrium|lobby|lounge|foyer)\b", text)
            and _has(r"\b(?:upholstery|cushions?|sofas?|bookcases?|seating)\b", text)
            and _has(r"\bno furniture,\s*shelving,\s*(?:plants,\s*)?people\b", text)):
        text = _replace(text, r"\bno furniture,\s*(?:shelving,\s*)?(?:plants,\s*)?(?=people\b)", "no ")
        text = ("Furnish the edges of the open hall at the ground level as a reading lounge. "
                "Place two inviting clusters of movable upholstered chairs and small timber tables beside the columns, "
                "low bookshelves and a few potted plants against the side walls, matching the reference colors and materials. "
                "Leave the central floor, entrances, windows, gallery and all circulation routes unobstructed. " + text)
    if (_has(r"\b(?:ceiling lights?|ceiling light strips?|recessed linear|light tracks?)\b", raw)
            and _has(r"\b(?:beams|frames|girders)\b", raw)
            and _has(r"\b(?:block-like|placeholder|unfinished|schematic)\b", raw)
            and not _has(r"\b(?:open-air|skylight|atrium|exposed ceiling|glass roof)\b", raw)):
        if _has(r"\bmodular seat", raw):
            return ("Finish the indoor ceiling continuously between the original beams with the ceiling treatment of image 2. "
                    "Use its fine panel joints and recessed light pattern, preserving all beams, heights and glazing. "
                    "Give each modular seat a softly tailored upholstered surface and precise seams, retaining its footprint. " + text)
        return "Complete the ceiling finish between existing beams in the materials of image 2, retaining all beams and glazing. " + text
    return text


def _correct_podium(text, blank_model=False):
    if (blank_model and _has(r"\bblank (?:vertical )?faces?\b", text)
            and _has(r"\bbalcon(?:y|ies)\b", text)
            and _has(r"\b(?:lower|base|podium) (?:\w+ ){0,2}(?:cantilevered|projecting) (?:boxes|floors|volumes)\b", text)):
        return ("Replace the solid fronts of the lower cantilevered boxes directly under the tower with continuous dark ribbon windows. "
                "Open a full row of glass bays along the entire length of each projecting floor between the tower and the entrance. "
                "Keep only narrow opaque slab edges above and below each row. Keep existing openings and the outline unchanged. " + text)
    solid = r"\b(?:solid|blank|opaque|plain) (?:\w+ ){0,3}(?:podiums?|plinths?|bases?)\b"
    if not (_has(r"\b(?:glazed|glazing|glass)\b", text) and _has(solid, text)
            and _has(r"\b(?:storefronts?|shopfronts?|shopping|retail)\b", text)):
        return text
    text = _replace(text, solid, "transparent multi-level glass podiums")
    text = _replace(text, r"\b(?:around|along|at) (?:the|their) base\b", "wrapping each podium level")
    return ("Glaze every unarticulated podium floor from street level up to the tower junction. Wrap all corners with "
            "clear shop windows, visible interiors and slim slab-edge bands aligned with the upper facade rhythm. "
            "Keep all existing openings, structural walls, columns, recesses and voids exactly as drawn. " + text)


def _detail_site(text, original):
    """Resolve conflicts between a woodland reference and a designed foreground."""
    # Only suppress explicit instructions to bring wildlife in from the reference.
    text = _replace(text, r"(?:最近处，|前景中，)?(?:保留|引入|添加|还原)图2[^。；]{0,16}动物活动[^。；]*[。；]", "")
    if not (_has(r"密林|林间|林地|森林", text)
            and _has(r"车行道|机动车道|人行横道|斑马线|车行路面", text)):
        return text
    grid = _sample(original, 100, 160)
    near = grid[-max(1, grid.shape[0] // 10):]
    red, green, blue = near.transpose(2, 0, 1)
    if np.mean((green > red) & (green - blue > .045)) > .90 and _has("草坡|天然坡地", text):
        return _replace(text, r"(?:延续|保留|维持)图1[^。；，]{0,10}城市车行路面[^。；]*", "保留图1连续的自然草坡和入口台阶")
    if np.mean((np.ptp(near, axis=2) < .04) & (red > .3) & (red < .95)) < .55:
        return text
    text = _replace(text, r"(?<!不)(?<!勿)(?<!禁)(?:覆盖|替代|取代)(?:原有|原本的|原)?(?:城市)?(?:车行道|道路|车道)[^。；]*",
                    "只在道路之外的种植带自然延伸")
    return ("Preserve the urban street foreground of image 1. Keep the complete original width of the continuous asphalt carriageway, "
            "road markings, raised curbs, pedestrian crossings, sidewalks and clear paved approach in their exact original positions. "
            "Confine mature trees to the original verges and planting beds beyond the pavement. Keep the street visible right to the edges. " + text)


def _correct_glass(text, raw):
    if (_has(r"夜间|夜空|夜景|深夜|夜幕|夜色", text)
            and _has(r"高层|塔楼|摩天|写字楼|办公楼", text)
            and _has(r"亮窗|灯光|照明", text)):
        text = _replace(text, r"均匀(?:暖白|白色|暖色)?(?:灯光|照明|灯火)", "错落明暗的局部室内光")
        return ("Photograph a dark glass facade at night. Keep the exact window grid. Leave most office "
                "bays dark and reflective. Light only irregular clusters of occupied rooms on different "
                "floors, with varied brightness, a few visible desks and ceiling lights set back in depth. "
                "Keep light sources below clipping and faint reflections on unlit panes. " + text)
    if ("树" not in text or not _has(r"(?:黑|深色|深灰|深绿|深蓝)(?:色|金属|铝合金|窗|边|钢){0,3}(?:框|玻璃)", text)
            or not _has(r"玻璃体|玻璃大厅|玻璃幕墙|玻璃立面|大面积玻璃|落地玻璃|整面玻璃|玻璃门厅", text)
            or not _has(r"日间|白天|晴天|日光|阳光", text)
            or _has(r"夜幕|深夜|夜景|蓝调时|蓝小时|黄昏|傍晚|日落", text)):
        return text
    result = ("Replace all the tinted placeholder glass with luminous, crystal-clear low-iron glazing in the same grid. "
              "See straight through the ground-level windows into a bright naturally lit interior with pale floors, "
              "exposed structure and receding ceiling lights. Soft silver-blue sky reflections brighten the upper panes. "
              "Only the thin frames remain dark. " + text +
              " 将画面内整排修剪成圆锥状、椭圆状的模型树全部擦掉。"
              "在原树位重新种上自然舒展的小型落叶乔木，细长分叉的浅灰树干，疏松不对称的横向树冠，树枝向外伸展，"
              "叶簇间清晰透出建筑。每株高度与原树相近，冠幅与枝条角度各不相同。")
    if _has(r"草坪|草地|草皮", raw):
        result += "前景为真实柔软的细叶草坪，自然斑驳色差。"
    return result


def _correct_details(text, raw, index, blank_model=False):
    if index == _MASSING:
        return _correct_podium(text, blank_model)
    if index == _DETAIL:
        return _correct_glass(text, raw)
    if index == _INTERIOR:
        return _correct_interior(_protect_window(text), raw)
    if (index == _AERIAL and _has(r"\b(?:distant islands?|green peninsula|outlying islands?)\b", raw)
            and _has(r"\b(?:streets?|road network|roads?)\b", raw)):
        return ("Resolve the distant island and peninsula landscape into a softly receding mosaic of tree groves, "
                "open lawns and shaded paths within the original shoreline. Replace white diagram strokes on land with "
                "narrow muted paved routes flanked by trees, preserving their alignment. "
                "Let the distant context read as softly translucent forms in cool atmospheric perspective. " + text)
    return text


def _facade_rhythm(text, variant):
    """Keep explicit module and palette evidence tied to its own facade type."""
    if variant == "gradient":
        if not (_has(r"\btower\b", text) and _has(r"\bsquare glass[- ](?:blocks?|panes?|cells?)\b", text)
                and _has(r"\b(?:blank|unarticulated)\b", text)
                and not _has(r"\b(?:avoid|without|no|not|never)\b[^.;]{0,50}\b(?:gradient|cantilevers?|projecting|colored)\b", text)):
            return text
        # Read the palette assigned to the projections, never the tower crown.
        tint = re.search(r"\bto ([a-z-]+(?: [a-z-]+){0,3}) (?:in|on|at) the (?:lower|lowest) "
                         r"(?:projecting|cantilevered) (?:volumes|boxes|floors)\b", text, re.I)
        if tint and _has(r"\b(?:pink|red|orange|peach|amber|coral|burgundy|yellow|green|teal|cyan|blue|violet|purple)\b", tint[1]):
            shade = ", above the warm soffit lights" if _has(r"\bwarm (?:interior|pin|lighting|light)", text) else ""
            return ("Wrap the highest horizontal cantilever directly beneath the tower in a vivid checker of translucent "
                    + tint[1] + " glass panes. Fill its long front and side faces with colored panes between thin mullions"
                    + shade + ". Match all the lower boxes at the same grid pitch. " + text)
    elif (variant == "massing" and _has(r"\bblank (?:vertical )?faces?\b", text)
          and _has(r"\b(?:staggered|alternating) square (?:window )?bays?\b", text)
          and not _has(r"\b(?:continuous balconies|irregular|random|double[- ]height|every third|half[- ]bay)\b", text)
          and not _has(r"\b(?:avoid|without|no|not|never)\b[^.;]{0,48}\b(?:staggered|alternating|balcon\w*)\b", text)):
        # Replace only the contradictory stacked module. Keep the original framing instruction first.
        slabs = r"\bstacked ((?:[\w-]+ )?)balcony slabs\b"
        railing = r", clear glass (?:balustrades|railings)"
        # Collapse a second description of that same alternating relief only if it ends the sentence.
        relief = (r"(?:, and alternating (?:folded )?relief panels(?: at regular intervals)?, "
                  r"following (?:[\w-]+ ){0,4}square bay rhythm"
                  r"(?: and (?:stepped )?offsets(?: of the \w+ (?:architecture|facade))?)?)?(?=\.)")
        if _has(slabs + railing + relief, text):
            return _replace(text, slabs + railing + relief,
                            r"a precise checkerboard of individual square \1balconies with clear glass railings. "
                            "Each balcony projects exactly one bay wide, followed by one equally wide recessed window. "
                            "Shift the balconies by one bay on the next floor, then repeat these same two rows up the whole tower. "
                            "Even gaps separate each compact balcony from its neighbors")
        return _replace(text, slabs, r"a precise checkerboard of individual square \1balconies, one bay wide with a full window bay "
                        "between neighbors, alternating by one bay on successive floors in an exact two-row repeat")
    return text


def _snow_slope(text, original):
    conflict = (r"(?:坡地|山坡|地面)(?:由|从)(?:积雪|雪地)(?:改为|换成|变为)(?:不平整的|绿色的?)?草坡"
                r"(?:、(?:低矮)?灌木)?(?:和裸露(?:的)?土壤)?")
    if (not _has(conflict, text) or not _has(r"松树|松干|针叶林|松林", text) or not _has(r"山地|山坡|坡地", text)
            or _has(r"(?:不|勿|禁止|避免|严禁|拒绝)[^，。；]{0,16}" + conflict, text)):
        return text
    grid = _sample(original, 100, 160)
    foreground = grid[3 * len(grid) // 4:]
    bright = (np.ptp(foreground, axis=2) < .05) & (foreground.min(2) > .80)
    if bright.mean() < .6:
        return text
    text = _replace(text, conflict, "保留图1整片坡地和前景的连续洁白积雪，松树在细腻的起伏雪面上投下清晰的冷蓝色阴影")
    text = _replace(text, r"低矮草地植被(?:和散落的岩石)?构成地表", "林下覆雪的起伏地形构成地表")
    return text.replace("草径与林间地面", "覆雪的林间小径")


def isolated_facade(original):
    """Detect a concentrated elevation with open margins on both sides.

    Use sustained vertical contrast rather than sky colour or a particular
    facade material. A lone stroke or a blank sketch is insufficient.
    """
    if original is None or original.shape[0] != 1 or min(original.shape[1:3]) < 64:
        return False
    rgb = cv2.resize(_sample(original, 512, 840), (420, 256), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    # Mature landscaping and other buildings at the frame edges already
    # supply spatial context. Don't tie their appearance to a model preview.
    sides = np.abs(cv2.Sobel(gray[36:208], cv2.CV_32F, 1, 0)) > .14
    if max(sides[:, :50].mean(), sides[:, -50:].mean()) > .05:
        return False
    gray = gray[48:192]
    dx = np.abs(cv2.Sobel(gray, cv2.CV_32F, 1, 0))
    dy = np.abs(cv2.Sobel(gray, cv2.CV_32F, 0, 1))
    edges = (dx > .14) & (dx > 2 * dy)
    cols = np.flatnonzero(edges.mean(axis=0) > .15)
    if len(cols) < 12 or np.mean(edges.any(axis=1)) < .45:
        return False
    left, right = cols[0] / gray.shape[1], (cols[-1] + 1) / gray.shape[1]
    return bool(left >= .12 and right <= .88 and .16 <= right - left <= .65)


def flat_midtones(original):
    """Look for sustained flat grey strips, where shade and cladding can be ambiguous."""
    if original is None:
        return False
    grid = _sample(original, 150, 240)
    wall = grid[len(grid) // 5:3 * len(grid) // 4]
    if not wall.size:
        return False
    gray = (np.ptp(wall, axis=2) < .03) & (wall[:, :, 0] > .42) & (wall[:, :, 0] < .88)
    spread = cv2.dilate(wall, _kernel(3)) - cv2.erode(wall, _kernel(3))
    tall = np.mean(gray & (spread.max(2) < .055), axis=0) > .55
    return bool(np.mean(tall) > .018)


def refine_scene(text, index, scene, original, ceiling, style):
    """Optional local edits to an automatic brief. Leave other materials and templates alone."""
    kind, level = scene.get("线稿类型"), scene.get("细分类型")
    if index == _MASSING and kind == "SU模型线稿" and style:
        return _facade_rhythm(text, style.template)
    if index == _DETAIL and kind == "SU模型线稿" and level == "精细模型":
        return _snow_slope(text, original)
    if (index == _DETAIL and kind == "手绘线稿" and level == "精细线稿"
            and _has(r"椭圆(?:形)?(?:开口|洞口)", text) and _has(r"网格|窗格|窗框", text)
            and "玻璃" in text and _has(r"曲面|流线|壳体|曲线", text)
            and not _has(r"(?:敞开|露天|贯通洞|通风口|无玻璃|无窗|(?:不|勿|禁止|严禁|避免)[^。；，]{0,12}玻璃)", text)):
        text = re.sub(r"椭圆(?:形)?(?:开口|洞口)", r"\g<0>（保留每处弧形洞口的外沿和进深，凹处现有窗格全部做成深色通透的弧面玻璃，"
                      "细密窗框后透出暖光和室内层次）", text, count=1)
        if _has(r"阴天|雨后|阴雨", text) and not _has(r"干燥|哑光|无反光|积雪|砂石|土路", text):
            text = _replace(text, r"路面有细缝和自然接触阴影", "画面下沿铺装连续，按图2实有的铺装光泽表现细缝分断的柔和倒影，"
                            "保留粗糙表面和自然接触阴影，干燥处仍为哑光")
        return text
    if (index == _INTERIOR and ceiling and ceiling in text
            and _has(r"\bshallow arch", ceiling) and _has(r"\b(?:translucent|diffusing)\b", ceiling)
            and _has(r"\b(?:white|milky)\b", ceiling) and _has(r"\bsilver\b", ceiling)
            and not _has(r"\b(?:dome\w*|circular|oculus|hub|rotunda|skylights?|central ring|pendants?|chandeliers?)\b", ceiling)):
        # Keep the original panel material, lighting and any additional constraints.
        revised = _replace(ceiling, r"\b(?:radial )?(?:ribs|beams) that converge (?:towards?|at) the (?:upper )?cent(?:er|re)"
                           r"(?: and continue outward as curved bands)?",
                           "parallel beams crossed by evenly spaced shallow arched ribs, repeating in perspective to the far wall")
        return text.replace(ceiling, revised, 1)
    return text


def _keep_subjects(text):
    """Resolve explicit empty-scene conflicts. Leave 'no additional people' alone."""
    text = _replace(text, r"\bno (?:people|persons|visitors|pedestrians|human figures)\b", "no additional people")
    text = _replace(text, r"\b(?:remove|erase|delete) (?:all |the )?(?:existing |drawn |placeholder )?(?:people|persons|human figures|pedestrians)\b",
                    "redraw the existing people naturally")
    return _replace(text, r"(?:清除|移除|去掉|删除|擦除)(?:所有|全部|图中|原有)*(?:人形占位|人物|人偶|人模|行人)", "原位重绘既有人物")


def automatic_mix(scene, reference):
    return _photo_mix(reference) if scene.get("线稿类型") == "照片底图" else 0.5


def finish_prompt(raw, index, scene, original, reference, ceiling="", request="", figures="", refine=False,
                  elevation=False):
    """Return (final rendering instruction, color-match strength).

    Recipe indices 0..9 correspond to the reviewed system prompt selection.
    For a manually specified request, suppress automatic detail corrections.
    Existing figures are only considered when upstream confirms their presence.
    """
    index = int(index)
    scene = scene or {}
    automatic = not str(request or "").strip()
    result = _aerial_prompt(raw, original, reference, automatic, refine) if index == _AERIAL else raw
    strength = automatic_mix(scene, reference)
    if scene.get("线稿类型") == "照片底图":
        result = _photo_prompt(result, index)
    if index == _INTERIOR:
        unfinished = scene.get("细分类型") == "体块模型" or scene.get("手动选择") == "室内 · 体块模型"
        result = _interior_prompt(result, unfinished, ceiling)
    if automatic:
        if index == _DETAIL and scene.get("细分类型") == "精细模型" and scene.get("线稿类型") == "SU模型线稿":
            result = _detail_site(result, original)
        # The complete elevation brief defines its own lower floors, including opaque relief.
        if not (index == _MASSING and elevation):
            result = _correct_details(result, raw, index, scene.get("细分类型") == "体块模型")
        if index == _MASSING and scene.get('线稿类型') == '手绘线稿':
            result = resolve_ink(result)
        if figures and str(figures).strip().upper() not in ("", "NONE", "无"):
            result = _keep_subjects(result)
    return result, strength

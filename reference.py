"""Prepare independent views of a design reference for analysis and sampling."""


def curved_massing_base(base, softening=0.5):
    """Ease planar corners for the sampler, retaining a finer scale at recesses."""
    if softening <= 0:
        return base
    import cv2
    import numpy as np
    import torch

    def soften(frame):
        h, w, channels = frame.shape
        if channels != 3 or min(h, w) < 32:
            return frame
        # Measure in image-relative units, independently of the output resolution.
        def scaled_size(edge):
            return (max(1, round(w * edge / max(w, h))), max(1, round(h * edge / max(w, h))))

        pixels = frame.detach().float().cpu().numpy()
        rgb = np.clip(np.rint(pixels * 255), 0, 255).astype(np.uint8)
        planes = cv2.resize(rgb, scaled_size(384), interpolation=cv2.INTER_AREA)
        if np.ptp(planes, axis=2).mean() > 12:
            return frame
        # Preserve a model with already developed dark glazing or architectural linework.
        if np.mean(cv2.cvtColor(planes, cv2.COLOR_RGB2GRAY) < 64) >= .01:
            return frame
        core = cv2.medianBlur(planes, 21)
        # Thin outlines on white disappear at this scale. Require shaded planes.
        tone = cv2.cvtColor(core, cv2.COLOR_RGB2GRAY)
        if np.mean((tone > 32) & (tone < 230)) < .10 or tone.std() < 8:
            return frame
        # Keep eligibility fixed. Change the spatial support, not the opacity of
        # the original hard edges. Bound the work area for small external values.
        if softening < .5:
            planes = cv2.resize(rgb, scaled_size(192 / max(.25, softening)), interpolation=cv2.INTER_AREA)
            core = cv2.medianBlur(planes, 21)
        fine = cv2.GaussianBlur(planes, (0, 0), .76)
        dark = cv2.erode(cv2.cvtColor(fine, cv2.COLOR_RGB2GRAY),
                         cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (21, 21)))
        # Dark window bands and undersides are evidence for the original openings.
        retain = np.clip((132. - dark.astype(np.float32)) / 52., 0, 1)
        retain = cv2.GaussianBlur(retain, (0, 0), 6)[:, :, None]
        volume = cv2.GaussianBlur(cv2.medianBlur(core, 31), (0, 0), 3)
        blend = fine * retain + volume * (1 - retain)
        result = (blend * .935 + fine * .065).astype(np.uint8)
        resized = cv2.resize(result, (w, h), interpolation=cv2.INTER_CUBIC)
        output = torch.from_numpy(resized).float().div_(255).to(frame)
        return frame.lerp(output, softening / .25) if softening < .25 else output

    frames = list(base)
    result = [soften(frame) for frame in frames]
    return base if all(a is b for a, b in zip(frames, result)) else torch.stack(result)


def prepare_reference(base, reference, pad_for_vision, crop_for_sampling, sample_size=768):
    """Return the full reference for vision and an optional upper-centre detail for sampling.

    Both paths start from the original BHWC image. A disabled path passes through
    the same tensor without resampling, cropping or adding a border.
    """
    if not pad_for_vision and not crop_for_sampling:
        return reference, reference

    from comfy.utils import common_upscale

    source = reference.movedim(-1, 1)
    vision = sampling = reference
    if pad_for_vision:
        batch, channels, height, width = source.shape
        target_h, target_w = base.shape[1:3]
        scale = min(target_w / width, target_h / height)
        fit_w, fit_h = max(1, int(width * scale)), max(1, int(height * scale))
        resized = common_upscale(source, fit_w, fit_h, "lanczos", "disabled")
        canvas = source.new_zeros((batch, channels, target_h, target_w))
        x, y = (target_w - fit_w) // 2, (target_h - fit_h) // 2
        canvas[:, :, y:y + fit_h, x:x + fit_w] = resized
        vision = canvas.movedim(1, -1)

    if crop_for_sampling:
        if sample_size < 1:
            raise ValueError("sample_size must be positive")
        # Keep 60% of the centred square, offset slightly above its midpoint.
        side = round(sample_size * 5 / 3)
        x, y = (side - sample_size) // 2, round(sample_size / 4)
        square = common_upscale(source, side, side, "lanczos", "center")
        sampling = square[:, :, y:y + sample_size, x:x + sample_size].movedim(1, -1)
    return vision, sampling

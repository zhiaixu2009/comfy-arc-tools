"""Prepare independent views of a design reference for analysis and sampling."""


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

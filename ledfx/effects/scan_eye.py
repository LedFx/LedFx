"""How the eye of a scan moves: the same in every effect that has one."""


def move_eye(
    place: float,
    returning: bool,
    step: float,
    *,
    strip_length: int,
    eye_width: int,
    bounce: bool,
) -> tuple[float, bool]:
    """Where the eye begins after a step, and whether it is on its way back.
    With bounce it turns where it touches an end of the strip. Without, what
    leaves the strip at the end comes in again at the start."""
    place += -step if returning else step
    if place < 0:
        return 0.0, False
    if bounce:
        last_place = float(strip_length - eye_width)
        if place > last_place:
            return last_place, True
    elif place > strip_length:
        place %= strip_length
    return place, returning

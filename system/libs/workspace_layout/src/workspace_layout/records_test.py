import pytest
from pydantic import ValidationError

from workspace_layout.errors import InvalidLayoutValueError
from workspace_layout.records import Frame
from workspace_layout.records import parse_frame


@pytest.mark.parametrize(
    "values",
    [
        (0.1, 0.2, 0.5, 0.5),
        (0.0, 0.0, 1.0, 1.0),
        # Hanging off the left, the right, and the bottom of the backdrop, where a drag may leave a window.
        (-0.3, 0.1, 0.5, 0.5),
        (0.8, 0.1, 0.5, 0.5),
        (0.1, 0.9, 0.5, 0.5),
        # As far off either side as a frame goes: wholly off the left, and its left edge at the right edge.
        (-0.5, 0.0, 0.5, 0.5),
        (1.0, 0.0, 0.5, 0.5),
    ],
)
def test_a_frame_may_hang_off_the_sides_and_the_bottom_of_the_backdrop(
    values: tuple[float, float, float, float],
) -> None:
    x, y, width, height = values
    frame = Frame(x=x, y=y, width=width, height=height)
    assert (frame.x, frame.y, frame.width, frame.height) == values


@pytest.mark.parametrize(
    ("values", "fragment"),
    [
        ((0.0, 0.0, 1.5, 1.0), "width and height are fractions in 0..1"),
        ((0.0, 0.0, 0.5, -0.1), "width and height are fractions in 0..1"),
        ((0.1, -0.1, 0.5, 0.5), "top edge is inside the backdrop"),
        ((0.1, 1.1, 0.5, 0.5), "top edge is inside the backdrop"),
        ((-0.6, 0.1, 0.5, 0.5), "reaches the backdrop"),
        ((1.1, 0.1, 0.5, 0.5), "reaches the backdrop"),
        # Not a number is in no range.
        ((float("nan"), 0.1, 0.5, 0.5), "reaches the backdrop"),
        ((0.1, float("nan"), 0.5, 0.5), "top edge is inside the backdrop"),
        ((0.1, 0.1, float("nan"), 0.5), "width and height are fractions in 0..1"),
    ],
)
def test_a_frame_out_of_reach_of_the_backdrop_is_refused(
    values: tuple[float, float, float, float], fragment: str
) -> None:
    x, y, width, height = values
    with pytest.raises(ValidationError, match=fragment):
        Frame(x=x, y=y, width=width, height=height)


def test_a_frame_parses_from_its_text_form_and_names_what_is_wrong_with_one_that_does_not() -> None:
    assert parse_frame("-0.25,0.1,0.5,0.6") == Frame(x=-0.25, y=0.1, width=0.5, height=0.6)
    with pytest.raises(InvalidLayoutValueError, match="reaches the backdrop"):
        parse_frame("1.5,0.1,0.5,0.6")
    with pytest.raises(InvalidLayoutValueError, match="not '0,0,1'"):
        parse_frame("0,0,1")
    with pytest.raises(InvalidLayoutValueError, match="in fractions of the backdrop"):
        parse_frame("0,0,half,1")

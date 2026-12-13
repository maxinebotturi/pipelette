import pytest

from pipelette.sms import MAX_PARTS, mask, plan, shorten


def test_plain_text_uses_the_basic_alphabet():
    how = plan("Backup done, 42 files.")

    assert how.unicode is False
    assert how.units == 22
    assert how.parts == 1


@pytest.mark.parametrize(
    "text", ["été déjà là", "Où es-tu ? Ça ira", "prix : 5 £, 3 $ ou 4 ¥", "@_!"]
)
def test_common_accents_stay_in_the_basic_alphabet(text):
    assert plan(text).unicode is False


@pytest.mark.parametrize("text", ["ê", "ç", "â", "œ", "ë", "“quotes”", "ok 👍", "—", "‘"])
def test_other_characters_switch_to_unicode(text):
    assert plan(text).unicode is True


def test_extended_characters_take_two_places():
    assert plan("€").units == 2
    assert plan("[a]").units == 5
    assert plan("{}").units == 4
    assert plan("€").unicode is False


def test_an_emoji_takes_two_places_in_unicode():
    assert plan("👍").units == 2
    assert plan("é👍").units == 3


@pytest.mark.parametrize(
    ("length", "parts"),
    [(1, 1), (160, 1), (161, 2), (306, 2), (307, 3), (459, 3), (460, 4), (612, 4), (613, 5)],
)
def test_parts_of_a_basic_text(length, parts):
    assert plan("a" * length).parts == parts


@pytest.mark.parametrize(
    ("length", "parts"),
    [(1, 1), (70, 1), (71, 2), (134, 2), (135, 3), (201, 3), (202, 4), (268, 4), (269, 5)],
)
def test_parts_of_a_unicode_text(length, parts):
    assert plan("ê" * length).parts == parts


def test_one_accent_shrinks_the_room_of_the_whole_text():
    assert plan("a" * 100).parts == 1
    assert plan("a" * 99 + "ê").parts == 2


def test_longest_accepted_texts():
    assert plan("a" * 612).parts == MAX_PARTS
    assert plan("ê" * 268).parts == MAX_PARTS


def test_mask_keeps_only_the_last_two_digits():
    assert mask("+33639980042") == "…42"
    assert "3398" not in mask("+33639980042")


def test_text_that_fits_is_not_shortened():
    assert shorten("Backup done.") == "Backup done."
    assert shorten("a" * 612) == "a" * 612
    assert shorten("ê" * 268) == "ê" * 268
    assert shorten("") == ""


@pytest.mark.parametrize("text", ["a" * 613, "a" * 2000, "ê" * 269, "word " * 200, "👍" * 300])
def test_text_too_long_is_cut_to_fit_and_marked(text):
    shortened = shorten(text)

    assert plan(shortened).parts == MAX_PARTS
    assert shortened.endswith("...")
    assert text.startswith(shortened[:-3])


def test_shortening_keeps_as_much_as_fits():
    assert shorten("a" * 613) == "a" * 609 + "..."
    assert shorten("ê" * 269) == "ê" * 265 + "..."

"""Shop talk parsed without a model: numbers, units and prices the owner actually said."""

from app.spoken import merge_stock, parse_number, parse_stock_lines


def test_hinglish_line_gives_name_quantity_and_price():
    (sugar,) = parse_stock_lines("do kilo cheeni pachaas rupaye kilo")
    assert (sugar.name, sugar.quantity, sugar.unit, sugar.price_paise) == ("cheeni", 2, "kg", 5000)


def test_several_products_in_one_breath():
    items = parse_stock_lines("do kilo cheeni pachaas rupaye kilo, aur ek kilo chawal sattar rupaye")
    assert [(item.name, item.quantity, item.price_paise) for item in items] == [
        ("cheeni", 2, 5000),
        ("chawal", 1, 7000),
    ]


def test_devanagari_transcript():
    items = parse_stock_lines("चीनी 20 किलो 44 रुपये, दूध 5 पैकेट 34 रुपये")
    assert [(item.name, item.quantity, item.unit, item.price_paise) for item in items] == [
        ("चीनी", 20, "kg", 4400),
        ("दूध", 5, "packet", 3400),
    ]


def test_hundreds_and_fractions():
    (masala,) = parse_stock_lines("ek sau pachaas rupaye wala masala do kilo")
    assert (masala.name, masala.quantity, masala.price_paise) == ("masala", 2, 15000)
    (gud,) = parse_stock_lines("dedh kilo gud chalis rupaye")
    # 1.5 kg of jaggery is 1500 g, so the quantity stays a whole number.
    assert (gud.quantity, gud.unit, gud.price_paise) == (1500, "g", 4000)


def test_a_greeting_is_not_a_stock_line():
    assert parse_stock_lines("namaste kaise ho") == []
    assert parse_stock_lines("") == []


def test_greetings_are_recognised_and_stock_lines_are_not():
    from app.spoken import detect_small_talk

    assert detect_small_talk("namaste") == "greeting"
    assert detect_small_talk("good morning") == "greeting"
    assert detect_small_talk("hello kaise ho") == "howareyou"
    assert detect_small_talk("do kilo cheeni pachaas rupaye") is None
    assert detect_small_talk("kya hai stock") is None


def test_model_item_missing_its_price_gets_the_spoken_one():
    merged = merge_stock(
        [{"name": "चीनी", "quantity": 2, "unit": "kg", "price_paise": 0}],
        "do kilo cheeni pachaas rupaye kilo",
    )
    assert merged == [{"name": "चीनी", "quantity": 2, "unit": "kg", "price_paise": 5000}]


def test_a_line_the_model_missed_is_not_dropped():
    merged = merge_stock(
        [{"name": "cheeni", "quantity": 2, "unit": "kg", "price_paise": 5000}],
        "do kilo cheeni pachaas rupaye kilo aur ek kilo chawal sattar rupaye",
    )
    assert [line["name"] for line in merged] == ["cheeni", "chawal"]
    assert merged[1]["price_paise"] == 7000


def test_a_count_already_converted_to_base_units_is_not_converted_again():
    merged = merge_stock(
        [{"name": "अंडे", "quantity": 120, "unit": "pc", "price_paise": 400}],
        "दस दर्जन अंडे, चार रुपये अंडा",
    )
    assert merged[0]["quantity"] == 120
    assert merged[0]["unit"] in ("pc", "dozen")

    copied = merge_stock(
        [{"name": "अंडे", "quantity": 10, "unit": "pc", "price_paise": 0}],
        "दस दर्जन अंडे",
    )
    assert copied[0]["unit"] == "dozen", "the model copied the count, so the spoken pack unit applies"


def test_devanagari_compound_numbers_parse():
    assert parse_number("अठारह") == 18
    assert parse_number("बारह") == 12
    assert parse_number("पचानवे") == 95
    assert parse_number("पन्नास") == 50


def test_a_count_beside_the_goods_is_read_even_when_it_is_also_a_verb():
    """The plan can hear "do maggi" as "give maggi" and default the quantity; the words still say two."""
    from app.spoken import quantity_near

    assert quantity_near("Fatima ko do maggi udhaar likh do", "maggi") == 2
    assert quantity_near("do kilo cheeni de do", "cheeni") == 2
    assert quantity_near("maggi char bottle bech do", "maggi") == 4


def test_money_beside_the_goods_is_not_a_count():
    from app.spoken import quantity_near

    assert quantity_near("maggi 40 rupaye", "maggi") == 0
    assert quantity_near("maggi 40 ka", "maggi") == 0
    assert quantity_near("maggi bech do", "maggi") == 0
    assert quantity_near("Savita ko 500 diye", "maggi") == 0


def test_a_tail_that_only_restates_the_ack_is_not_said_twice():
    """Closing spoke "aaj koi bikri nahi… dukaan band kar di" and the queued say repeated it."""
    from app.spoken import already_said

    ack = "आज कोई बिक्री दर्ज नहीं हुई। दुकान बंद कर दी, खाता सुरक्षित है।"
    assert already_said("दुकान बंद कर दी गई है।", ack)
    assert already_said("The shop is closed.", "No sales recorded today. The shop is closed and the books are safe.")
    assert already_said("दुकान बंद।", "दुकान बंद कर दी, खाता सुरक्षित है।")


def test_a_tail_that_adds_something_is_kept():
    from app.spoken import already_said

    ack = "दुकान बंद कर दी, खाता सुरक्षित है।"
    assert not already_said("कल सुबह नौ बजे खोलिए।", ack)
    assert not already_said("Do cartons doodh kal aayenge.", ack)


def test_inline_pack_size_overrides_box_count_without_double_converting():
    from app.spoken import merge_stock

    text = "2 box juice jisme 24 pack per box hai 10 rupees each"
    for quantity, unit in [(2, "box"), (48, "packet")]:
        lines = merge_stock([{"name": "juice", "quantity": quantity, "unit": unit}], text)
        assert lines == [{"name": "juice", "quantity": 48, "unit": "packet", "price_paise": 1000}]

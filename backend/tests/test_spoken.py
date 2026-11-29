"""Shop talk parsed without a model: numbers, units and prices the owner actually said."""

from app.spoken import merge_stock, parse_stock_lines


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

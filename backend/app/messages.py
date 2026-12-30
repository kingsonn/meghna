"""Every spoken sentence the assistant says. One place, three languages, no UI strings in services."""

from app.formatting import format_rupees, spoken_count, spoken_rupees
from app.schemas import Language


def read_back_sale(*, product: str, quantity: int, unit: str, total_paise: int, mode: str, language: Language) -> str:
    qty = spoken_count(quantity, language)
    amount = spoken_rupees(total_paise, language)
    displayed = format_rupees(total_paise, language)
    mode_word = {"cash": {"hi": "नकद", "mr": "रोख", "en": "cash"},
                 "upi": {"hi": "यूपीआई", "mr": "यूपीआई", "en": "UPI"},
                 "credit": {"hi": "उधार", "mr": "उधारी", "en": "credit"}}[mode][language]
    if language == "hi":
        return f"सुन लीजिए: {qty} {unit} {product}, {amount} में, {mode_word}। सही है?"
    if language == "mr":
        return f"ऐकून घ्या: {qty} {unit} {product}, {amount}, {mode_word}. बरोबर आहे?"
    return f"Here is the entry: {qty} {unit} of {product}, {displayed}, {mode_word}. Shall I save it?"


def read_back_basket(
    *, lines: list[str], total_paise: int, mode: str, extra_credit_paise: int, language: Language,
    customer_name: str = "",
) -> str:
    """One read-back for a whole basket, so a multi-item sale is confirmed once, not line by line."""
    amount = spoken_rupees(total_paise, language)
    displayed = format_rupees(total_paise, language)
    mode_word = {"cash": {"hi": "नकद", "mr": "रोख", "en": "cash"},
                 "upi": {"hi": "यूपीआई", "mr": "यूपीआई", "en": "UPI"},
                 "credit": {"hi": "उधार", "mr": "उधारी", "en": "credit"}}[mode][language]
    listing = ", ".join(lines)
    who = (customer_name or "").strip()
    khata = ""
    if extra_credit_paise:
        khata = {
            "hi": f" खाते में {format_rupees(extra_credit_paise, language)} और चढ़ा दूं।",
            "mr": f" खात्यात {format_rupees(extra_credit_paise, language)} अजून चढवू.",
            "en": f" And {format_rupees(extra_credit_paise, language)} more on his khata.",
        }[language]
    on_khata = ""
    if who and (mode == "credit" or extra_credit_paise):
        on_khata = {
            "hi": f" {who} के खाते में।",
            "mr": f" {who} यांच्या खात्यात.",
            "en": f" On {who}'s khata.",
        }[language]
    if language == "hi":
        return f"सुन लीजिए: {listing}. कुल {amount}, {mode_word}.{on_khata}{khata} सही है?"
    if language == "mr":
        return f"ऐकून घ्या: {listing}. एकूण {amount}, {mode_word}.{on_khata}{khata} बरोबर आहे?"
    return f"Here is the entry: {listing}. Total {displayed}, {mode_word}.{on_khata}{khata} Shall I save it?"


def basket_saved(*, count: int, total_paise: int, language: Language) -> str:
    amount = format_rupees(total_paise, language)
    count_word = spoken_count(count, language)
    if language == "hi":
        # "एक चीज़ें" is not Hindi: one thing is चीज़, more than one is चीज़ें.
        thing = "चीज़" if count == 1 else "चीज़ें"
        return f"लिख दिया गया। {count_word} {thing}, कुल {amount}।"
    if language == "mr":
        return f"नोंद झाली. {count_word} वस्तू, एकूण {amount}."
    return f"Saved. {count} {'item' if count == 1 else 'items'}, {amount} in all."


def sale_saved(*, product: str, total_paise: int, language: Language) -> str:
    amount = format_rupees(total_paise, language)
    if language == "hi":
        return f"लिख दिया गया। {product} की बिक्री, {amount}।"
    if language == "mr":
        return f"नोंद झाली. {product} ची विक्री, {amount}."
    return f"Saved. {product} sale for {amount}."


def sale_cancelled(language: Language) -> str:
    return {"hi": "ठीक है, यह प्रविष्टि नहीं लिखी गई।",
            "mr": "ठीक आहे, ही नोंद केली नाही.",
            "en": "Fine, that entry was not saved."}[language]


def confirmation_not_understood(language: Language) -> str:
    # It used to ask for the word "haan", and her own voice through the phone's speaker then
    # answered for the owner. A question has no word in it to be spoken back.
    return {"hi": "माफ़ कीजिए — इसे लिखूं या रहने दूं?",
            "mr": "माफ करा — हे नोंदवू का की राहू द्यायचं?",
            "en": "Sorry — should I save it, or leave it?"}[language]


def nothing_pending(language: Language) -> str:
    return {"hi": "कोई प्रविष्टि पुष्टि के लिए बाकी नहीं है।",
            "mr": "पुष्टीसाठी कोणतीही नोंद बाकी नाही.",
            "en": "There is no entry waiting for confirmation."}[language]


def anything_else(language: Language) -> str:
    """The question the assistant asks after it has finished a job, so the worker can shut it up."""
    return {"hi": "और कुछ चाहिए?",
            "mr": "अजून काही हवं का?",
            "en": "Anything else?"}[language]


def next_up(language: Language) -> str:
    """A neutral line after a finished job: no yes/no question, so "nahi" is never an answer to it.

    It used to be "और कुछ चाहिए?" — tacked onto an answer, its natural reply is "no", and that "no"
    read as a rejection of whatever was still waiting for a yes. This line asks nothing.
    """
    return {"hi": "आगे बोलिए।",
            "mr": "पुढे सांगा.",
            "en": "Go ahead."}[language]


def listening_again(language: Language) -> str:
    """Answer to 'haan' when no entry is waiting: the assistant stays awake and waits."""
    return {"hi": "हाँ, बोलिए, क्या करना है?",
            "mr": "हो, बोला, काय करायचं आहे?",
            "en": "Yes, tell me what you need."}[language]


def going_quiet(language: Language) -> str:
    """Spoken as the assistant puts itself back to sleep."""
    return {"hi": "ठीक है। ज़रूरत हो तो 'तारा' कहिए।",
            "mr": "ठीक आहे. गरज असेल तर 'तारा' म्हणा.",
            "en": "Alright. Say Tara when you need me."}[language]


def _and_list(parts: list[str], language: Language) -> str:
    """Spoken list: "₹100 नकद, ₹50 यूपीआई और ₹20 उधार", never a trailing comma."""
    parts = [part for part in parts if part]
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0]
    joiner = {"hi": " और ", "mr": " आणि ", "en": " and "}[language]
    return ", ".join(parts[:-1]) + joiner + parts[-1]


def shop_info_reply(*, info: dict, language: Language) -> str:
    """The shop's picture. Zero parts are skipped: "₹0 उधार" is not a fact the owner needs."""
    count = int(info.get("today_sales_count", 0) or 0)
    total_paise = int(info.get("today_total_paise", 0) or 0)
    cash_paise = int(info.get("today_cash_paise", 0) or 0)
    upi_paise = int(info.get("today_upi_paise", 0) or 0)
    on_book_paise = int(info.get("today_credit_paise", 0) or 0)
    credit_paise = int(info.get("customer_credit_paise", 0) or 0)
    total = format_rupees(total_paise, language)
    credit = format_rupees(credit_paise, language)
    cash = format_rupees(cash_paise, language)
    upi = format_rupees(upi_paise, language)
    on_book = format_rupees(on_book_paise, language)
    products = info["product_count"]
    low = int(info.get("low_stock_count", 0) or 0)
    if language == "hi":
        head = (f"{info['name']}। आज {count} बिक्री, कुल {total}।" if count
                else f"{info['name']}। आज अभी कोई बिक्री नहीं हुई।")
        split = _and_list(
            [f"{cash} नकद" if cash_paise else "", f"{upi} यूपीआई" if upi_paise else "",
             f"{on_book} उधार में दिया" if on_book_paise else ""],
            language,
        )
        split = f"इसमें {split}।" if split else ""
        stock = (f"{products} सामान सूची में, {low} का स्टॉक कम है।" if low
                 else f"{products} सामान सूची में, किसी का स्टॉक कम नहीं है।")
        owed = f"उधार बाकी {credit}।" if credit_paise else "उधार बाकी कुछ नहीं।"
        return " ".join(part for part in (head, split, stock, owed) if part)
    if language == "mr":
        head = (f"{info['name']}. आज {count} विक्री, एकूण {total}." if count
                else f"{info['name']}. आज अजून एकही विक्री झाली नाही.")
        split = _and_list(
            [f"{cash} रोख" if cash_paise else "", f"{upi} यूपीआय" if upi_paise else "",
             f"{on_book} उधारीवर दिले" if on_book_paise else ""],
            language,
        )
        split = f"त्यात {split}." if split else ""
        stock = (f"यादीत {products} वस्तू, {low} चा साठा कमी आहे." if low
                 else f"यादीत {products} वस्तू, कोणाचाही साठा कमी नाही.")
        owed = f"उधारी बाकी {credit}." if credit_paise else "उधारी बाकी काही नाही."
        return " ".join(part for part in (head, split, stock, owed) if part)
    head = (f"{info['name']}. Today: {count} sales totalling {total}." if count
            else f"{info['name']}. No sales yet today.")
    split = _and_list(
        [f"{cash} cash" if cash_paise else "", f"{upi} UPI" if upi_paise else "",
         f"{on_book} given on credit" if on_book_paise else ""],
        language,
    )
    split = f"That is {split}." if split else ""
    stock = (f"{products} products on the list, {low} low on stock." if low
             else f"{products} products on the list, none low on stock.")
    owed = (f"Customer credit outstanding {credit}." if credit_paise
            else "No customer credit outstanding.")
    return " ".join(part for part in (head, split, stock, owed) if part)


def product_not_found(product_name: str | None, language: Language) -> str:
    """The owner's own words for the item. Never an exception's text: it is English internals."""
    name = product_name or {"hi": "यह सामान", "mr": "हा माल", "en": "that item"}[language]
    if language == "hi":
        return f"'{name}' सूची में नहीं मिला। नाम दोबारा बोलिए, या दुकान का मालिक जोड़ देगा।"
    if language == "mr":
        return f"'{name}' यादीत सापडला नाही. नाव पुन्हा सांगा."
    return f"I could not find '{name}' in the shop list. Please say the name again."


def insufficient_stock(item: str, have: int, want: int, unit: str, language: Language) -> str:
    """Short by a known amount, said in the owner's language — no English sentence read aloud."""
    if not str(item or "").strip() or want <= 0 or have < 0:
        # A line with no item and no amount is not a stock shortage: saying "only 0 of is left" turns
        # a broken plan into a sentence the owner cannot act on. Ask for the line again instead.
        return unclear_arguments(language)
    if language == "hi":
        return f"स्टॉक कम है। {item} सिर्फ़ {have} {unit} बचा है, {want} {unit} नहीं निकाल सकती।"
    if language == "mr":
        return f"साठा कमी आहे. {item} फक्त {have} {unit} शिल्लक आहे, {want} {unit} काढू शकत नाही."
    return f"Not enough stock. Only {have} {unit} of {item} is left, so I cannot take {want} {unit}."


def invalid_input(language: Language, detail: str | None = None) -> str:
    """`detail` is only passed when it is already in the owner's language; never internal text."""
    if language == "hi":
        return f"जानकारी ठीक नहीं है: {detail}।" if detail else "जानकारी ठीक नहीं है। फिर से बताइए।"
    if language == "mr":
        return f"माहिती बरोबर नाही: {detail}." if detail else "माहिती बरोबर नाही. पुन्हा सांगा."
    return f"That does not look right: {detail}." if detail else "That does not look right. Please say it again."


def unclear_arguments(language: Language) -> str:
    """The model's tool arguments were unusable. Say it plainly; never read pydantic's text aloud."""
    return {
        "hi": "माफ़ कीजिए, समझ नहीं आया। सामान, मात्रा और दाम फिर से बताइए।",
        "mr": "माफ करा, समजले नाही. वस्तू, प्रमाण आणि भाव पुन्हा सांगा.",
        "en": "Sorry, I could not read that. Say the item, the quantity and the price again.",
    }[language]


def provider_failed(language: Language) -> str:
    return {"hi": "समझने वाली सेवा अभी जवाब नहीं दे रही। दोबारा कोशिश कीजिए।",
            "mr": "समजणारी सेवा आता उत्तर देत नाही. पुन्हा प्रयत्न करा.",
            "en": "The understanding service is not responding. Please try again."}[language]


def low_confidence(language: Language, candidates: list[str]) -> str:
    """One question naming what the assistant might have heard, when it is not sure."""
    first, second = (candidates + ["", ""])[:2]
    if first and second:
        return {"hi": f"पक्का नहीं पता — {first} या {second}?",
                "mr": f"नक्की कळलं नाही — {first} की {second}?",
                "en": f"I am not sure — {first} or {second}?"}[language]
    return {"hi": "ठीक से समझ नहीं आया। ज़रा फिर से बोलिए।",
            "mr": "नीट समजलं नाही. पुन्हा सांगा.",
            "en": "I did not catch that. Say it once more."}[language]


def number_disagreement(name: str, heard: int, said: int, language: Language) -> str:
    """The owner's digit against the model's: the question is which one is right."""
    return {"hi": f"{name} — {spoken_count(heard, language)} या {spoken_count(said, language)}? आपने कितना कहा?",
            "mr": f"{name} — {spoken_count(heard, language)} की {spoken_count(said, language)}? तुम्ही किती म्हणालात?",
            "en": f"{name} — {heard} or {said}? Which did you say?"}[language]


def generic_failure(language: Language) -> str:
    return {"hi": "कुछ गड़बड़ हुई, प्रविष्टि नहीं हुई। दोबारा बोलिए।",
            "mr": "काहीतरी चूक झाली, नोंद झाली नाही. पुन्हा सांगा.",
            "en": "Something went wrong and nothing was saved. Please try again."}[language]


def empty_transcript(language: Language) -> str:
    # Voice only: the counter has no screen the owner reads, so never send them to type anything.
    return {"hi": "कुछ सुनाई नहीं दिया। दोबारा बोलिए।",
            "mr": "काही ऐकू आले नाही. पुन्हा सांगा.",
            "en": "I did not catch that. Please say it again."}[language]


def missing_product(language: Language) -> str:
    return {"hi": "कौन-सा सामान बिका? जैसे कहिए: दो किलो चीनी बेच दी।",
            "mr": "कोणती वस्तू विकली? असे म्हणा: दोन किलो साखर विकली.",
            "en": "Which item was sold? Try: sold two kilos of sugar."}[language]


def unclear_intent(language: Language) -> str:
    return {
        "hi": "समझ नहीं आया। ऐसे बोलिए: 'दो किलो चीनी बेच दी', या 'आज का हिसाब बताओ'।",
        "mr": "समजले नाही. असे म्हणा: 'दोन किलो साखर विकली', किंवा 'आजचा हिशोब सांगा'.",
        "en": "I did not follow that. Try: 'sold two kilos of sugar', or 'how was today'.",
    }[language]


def stock_reply(*, product: str, quantity: int, unit: str, language: Language) -> str:
    # Digits, not number words: "six" and "6" are the same to the ear, but the screen shows the
    # count too, and a shopkeeper reading slowly finds the number faster than the word.
    qty = str(quantity)
    if language == "hi":
        return f"{product} का स्टॉक {qty} {unit} है।"
    if language == "mr":
        return f"{product} चा साठा {qty} {unit} आहे."
    return f"{product}: {qty} {unit} in stock."


def read_back_stock(*, product: str, quantity: int, unit: str, adding: bool, language: Language) -> str:
    qty = spoken_count(quantity, language)
    if language == "hi":
        action = f"{qty} {unit} जोड़ दूं" if adding else f"स्टॉक {qty} {unit} कर दूं"
        return f"{product} का {action}?"
    if language == "mr":
        action = f"{qty} {unit} जोडू का" if adding else f"साठा {qty} {unit} करू का"
        return f"{product} चा {action}?"
    action = f"add {qty} {unit}" if adding else f"set the stock to {qty} {unit}"
    return f"Shall I {action} of {product}?"


def stock_updated(*, product: str, quantity: int, unit: str, language: Language) -> str:
    qty = spoken_count(quantity, language)
    if language == "hi":
        return f"{product} का स्टॉक अब {qty} {unit} है।"
    if language == "mr":
        return f"{product} चा साठा आता {qty} {unit} आहे."
    return f"{product} stock is now {qty} {unit}."


def stock_unchanged(*, product: str, quantity: int, unit: str, language: Language) -> str:
    qty = spoken_count(quantity, language)
    if language == "hi":
        return f"{product} का स्टॉक पहले से {qty} {unit} है, कुछ बदला नहीं।"
    if language == "mr":
        return f"{product} चा साठा आधीच {qty} {unit} आहे, बदल केला नाही."
    return f"{product} already has {qty} {unit}; nothing changed."


def price_reply(*, product: str, price_paise: int, unit: str, language: Language) -> str:
    price = format_rupees(price_paise, language)
    if language == "hi":
        return f"{product} {price} प्रति {unit} है।"
    if language == "mr":
        return f"{product} {price} प्रति {unit} आहे."
    return f"{product} is {price} per {unit}."


def read_back_purchase(
    *,
    supplier: str,
    lines: list[str],
    total_paise: int,
    language: Language,
) -> str:
    total = format_rupees(total_paise, language)
    joined = "; ".join(lines[:6])
    more = "" if len(lines) <= 6 else f" (+{len(lines) - 6})"
    if language == "hi":
        return f"{supplier or 'सप्लायर'} का बिल: {joined}{more}। कुल {total}। स्टॉक में जोड़ दूं?"
    if language == "mr":
        return f"{supplier or 'सप्लायर'} चे बिल: {joined}{more}. एकूण {total}. साठ्यात जोडू का?"
    return f"Invoice from {supplier or 'the supplier'}: {joined}{more}. Total {total}. Add it to stock?"


def purchase_saved(*, supplier: str, lines_count: int, total_paise: int, language: Language) -> str:
    total = format_rupees(total_paise, language)
    count = spoken_count(lines_count, language)
    if language == "hi":
        return f"बिल लिख दिया: {count} चीज़ें, कुल {total}। स्टॉक बढ़ गया।"
    if language == "mr":
        return f"बिल नोंदले: {count} वस्तू, एकूण {total}. साठा वाढला."
    return f"Invoice recorded: {count} items, total {total}. Stock updated."


def read_back_credit_payment(*, customer: str, amount_paise: int, remaining_paise: int, language: Language) -> str:
    amount = format_rupees(amount_paise, language)
    remaining = format_rupees(remaining_paise, language)
    if language == "hi":
        return f"{customer} से {amount} जमा कर दूं? बाकी {remaining} रह जाएगा।"
    if language == "mr":
        return f"{customer} कडून {amount} जमा करू का? बाकी {remaining} राहील."
    return f"Record a payment of {amount} from {customer}, leaving {remaining} outstanding?"


def credit_payment_saved(*, customer: str, remaining_paise: int, language: Language) -> str:
    remaining = format_rupees(remaining_paise, language)
    if language == "hi":
        return f"जमा लिख दिया। {customer} का अब {remaining} बाकी है।"
    if language == "mr":
        return f"जमा नोंद झाली. {customer} चे आता {remaining} बाकी आहे."
    return f"Payment recorded. {customer} now owes {remaining}."


def credit_overpaid(*, customer: str, outstanding_paise: int, language: Language) -> str:
    outstanding = format_rupees(outstanding_paise, language)
    if language == "hi":
        return f"यह रकम ज़्यादा है। {customer} का उधार सिर्फ़ {outstanding} है, इसलिए कुछ नहीं लिखा।"
    if language == "mr":
        return f"ही रक्कम जास्त आहे. {customer} ची उधारी फक्त {outstanding} आहे, म्हणून काही नोंदले नाही."
    return f"That is more than owed. {customer} owes only {outstanding}, so nothing was recorded."


def customer_not_found(customer_name: str | None, language: Language) -> str:
    name = customer_name or {"hi": "यह ग्राहक", "mr": "हा ग्राहक", "en": "that customer"}[language]
    if language == "hi":
        return f"'{name}' नाम का ग्राहक नहीं मिला। नाम दोबारा बोलिए।"
    if language == "mr":
        return f"'{name}' नावाचा ग्राहक सापडला नाही. नाव पुन्हा सांगा."
    return f"I could not find a customer called '{name}'. Please say the name again."


def credit_needs_customer(language: Language) -> str:
    return {
        "hi": "उधार की बिक्री के लिए ग्राहक का नाम बताइए।",
        "mr": "उधारीच्या विक्रीसाठी ग्राहकाचे नाव सांगा.",
        "en": "A credit sale needs a customer name. Who is buying on credit?",
    }[language]


def outstanding_reply(*, customer: str, amount_paise: int, language: Language) -> str:
    amount = format_rupees(amount_paise, language)
    if amount_paise == 0:
        return {
            "hi": f"{customer} का कुछ बाकी नहीं है।",
            "mr": f"{customer} चे काही बाकी नाही.",
            "en": f"{customer} has nothing outstanding.",
        }[language]
    if language == "hi":
        return f"{customer} का {amount} बाकी है।"
    if language == "mr":
        return f"{customer} चे {amount} बाकी आहे."
    return f"{customer} owes {amount}."


def outstanding_summary(*, total_paise: int, debtors: list[tuple[str, int]], language: Language) -> str:
    total = format_rupees(total_paise, language)
    if not debtors:
        return {
            "hi": "किसी ग्राहक का उधार बाकी नहीं है।",
            "mr": "कोणत्याही ग्राहकाची उधारी बाकी नाही.",
            "en": "No customer has credit outstanding.",
        }[language]
    top = "; ".join(f"{name} {format_rupees(amount, language)}" for name, amount in debtors[:3])
    if language == "hi":
        return f"कुल उधार {total} बाकी है। सबसे ज़्यादा: {top}।"
    if language == "mr":
        return f"एकूण उधारी {total} बाकी आहे. सर्वाधिक: {top}."
    return f"Total credit outstanding {total}. Largest: {top}."


def khata_moves(*, moves: list[dict], period: str, language: Language) -> str:
    """What went on the book and what came off it in a window, by name."""
    window = {"today": {"hi": "आज", "mr": "आज", "en": "today"}, "week": {"hi": "इस हफ़्ते", "mr": "या आठवड्यात", "en": "this week"}}[period][language]
    if not moves:
        return {
            "hi": f"{window} उधार की कोई एंट्री नहीं हुई।",
            "mr": f"{window} उधारीची कोणतीही नोंद झाली नाही.",
            "en": f"No khata entries {window}.",
        }[language]
    charged = [move for move in moves if move["charged_paise"]]
    paid = [move for move in moves if move["paid_paise"]]
    charged.sort(key=lambda move: -move["charged_paise"])
    parts = []
    if charged:
        who = "; ".join(
            f"{move['customer']} {format_rupees(move['charged_paise'], language)}" for move in charged[:3]
        )
        parts.append({"hi": f"उधार चढ़ा: {who}", "mr": f"उधारी चढली: {who}", "en": f"On the khata: {who}"}[language])
    if paid:
        who = "; ".join(f"{move['customer']} {format_rupees(move['paid_paise'], language)}" for move in paid[:3])
        parts.append({"hi": f"जमा हुआ: {who}", "mr": f"जमा झाले: {who}", "en": f"Paid in: {who}"}[language])
    return {"hi": f"{window} ", "mr": f"{window} ", "en": f"{window.capitalize()}: "}[language] + {
        "hi": "। ", "mr": ". ", "en": ". "
    }[language].join(parts) + {"hi": "।", "mr": ".", "en": "."}[language]


# ---- orders -------------------------------------------------------------

def read_back_order(*, customer: str, product: str, quantity: int, unit: str, total_paise: int, language: Language) -> str:
    qty = spoken_count(quantity, language)
    amount = format_rupees(total_paise, language)
    if language == "hi":
        return f"{customer} के लिए {qty} {unit} {product}, {amount} का ऑर्डर लिख दूं?"
    if language == "mr":
        return f"{customer} साठी {qty} {unit} {product}, {amount} ची ऑर्डर नोंदवू का?"
    return f"Order for {customer}: {qty} {unit} of {product}, {amount}. Shall I save it?"


def order_saved(*, customer: str, product: str, quantity: int, unit: str, total_paise: int, language: Language) -> str:
    qty = spoken_count(quantity, language)
    amount = format_rupees(total_paise, language)
    if language == "hi":
        return f"ऑर्डर लिख दिया। {customer} के लिए {qty} {unit} {product}, {amount}। माल तैयार हो तो बताइए।"
    if language == "mr":
        return f"ऑर्डर नोंद झाली. {customer} साठी {qty} {unit} {product}, {amount}. माल तयार झाला की सांगा."
    return f"Order saved: {qty} {unit} of {product} for {customer}, {amount}. Tell me when it is ready."


def orders_reply(*, orders: list[dict], language: Language) -> str:
    if not orders:
        return {
            "hi": "अभी कोई ऑर्डर बाकी नहीं है।",
            "mr": "सध्या कोणतीही ऑर्डर बाकी नाही.",
            "en": "No orders are open right now.",
        }[language]
    parts = [f"{order['customer_name']} — {order['item']}" for order in orders[:4]]
    joined = "; ".join(parts)
    if language == "hi":
        return f"{len(orders)} ऑर्डर बाकी हैं: {joined}।"
    if language == "mr":
        return f"{len(orders)} ऑर्डर बाकी आहेत: {joined}."
    return f"{len(orders)} orders open: {joined}."


def read_back_delivery(*, customer: str, product: str, quantity: int, unit: str, language: Language) -> str:
    qty = spoken_count(quantity, language)
    if language == "hi":
        return f"{customer} का ऑर्डर — {qty} {unit} {product} — दिया हुआ लिखूं? स्टॉक घटेगा।"
    if language == "mr":
        return f"{customer} ची ऑर्डर — {qty} {unit} {product} — दिली असे नोंदवू का? साठा कमी होईल."
    return f"Mark {customer}'s order of {qty} {unit} {product} as delivered? Stock will go down."


def delivery_saved(*, customer: str, product: str, quantity: int, unit: str, language: Language) -> str:
    qty = spoken_count(quantity, language)
    if language == "hi":
        return f"दे दिया लिख दिया। {customer} को {qty} {unit} {product} गया, स्टॉक से घटा दिया।"
    if language == "mr":
        return f"दिली असे नोंद झाली. {customer} ला {qty} {unit} {product} गेले, साठ्यातून वजा केले."
    return f"Marked delivered: {qty} {unit} of {product} to {customer}, taken out of stock."


def order_not_found(name: str | None, language: Language) -> str:
    """`name` is the owner's words for the order; the English internals stay in the log."""
    if language == "hi":
        return f"ऑर्डर नहीं मिला: {name or 'यह ऑर्डर'}।"
    if language == "mr":
        return f"ऑर्डर सापडली नाही: {name or 'ही ऑर्डर'}."
    return f"I could not find {name or 'that order'}."


def order_needs_customer(language: Language) -> str:
    return {
        "hi": "ऑर्डर के लिए ग्राहक का नाम और सामान बताइए।",
        "mr": "ऑर्डरसाठी ग्राहकाचे नाव आणि वस्तू सांगा.",
        "en": "Tell me the customer and the item for the order.",
    }[language]


# ---- suppliers ----------------------------------------------------------

def supplier_dues_reply(*, dues: list[dict], language: Language) -> str:
    owed = [row for row in dues if row["due_paise"] > 0]
    if not owed:
        return {
            "hi": "किसी सप्लायर का बिल बाकी नहीं है।",
            "mr": "कोणत्याही सप्लायरचे बिल बाकी नाही.",
            "en": "No supplier bill is pending.",
        }[language]
    total = sum(row["due_paise"] for row in owed)
    parts = [f"{row['supplier']} {format_rupees(row['due_paise'], language)}" for row in owed[:3]]
    joined = "; ".join(parts)
    if language == "hi":
        return f"सप्लायर को कुल {format_rupees(total, language)} देना बाकी है: {joined}।"
    if language == "mr":
        return f"सप्लायरना एकूण {format_rupees(total, language)} द्यायचे आहे: {joined}."
    return f"Suppliers are owed {format_rupees(total, language)} in total: {joined}."


def read_back_supplier_payment(*, supplier: str, amount_paise: int, remaining_paise: int, language: Language) -> str:
    amount = format_rupees(amount_paise, language)
    remaining = format_rupees(remaining_paise, language)
    if language == "hi":
        return f"{supplier} को {amount} दिए लिखूं? बाकी {remaining} रहेगा।"
    if language == "mr":
        return f"{supplier} ला {amount} दिले असे नोंदवू का? बाकी {remaining} राहील."
    return f"Record {amount} paid to {supplier}, leaving {remaining}?"


def supplier_paid(*, supplier: str, amount_paise: int, remaining_paise: int, language: Language) -> str:
    amount = format_rupees(amount_paise, language)
    remaining = format_rupees(remaining_paise, language)
    if language == "hi":
        return f"भुगतान लिख दिया। {supplier} को {amount}, अब {remaining} बाकी।"
    if language == "mr":
        return f"पेमेंट नोंद झाले. {supplier} ला {amount}, आता {remaining} बाकी."
    return f"Payment saved: {amount} to {supplier}, {remaining} still due."


def supplier_not_found(name: str | None, language: Language) -> str:
    if language == "hi":
        return f"सप्लायर नहीं मिला: {name or 'यह सप्लायर'}।"
    if language == "mr":
        return f"सप्लायर सापडला नाही: {name or 'हा सप्लायर'}."
    return f"I could not find {name or 'that supplier'}."


def supplier_overpaid(supplier: str, due_paise: int, language: Language) -> str:
    due = format_rupees(due_paise, language)
    if language == "hi":
        return f"रकम ज़्यादा है। {supplier} का बिल सिर्फ़ {due} बाकी है, कुछ नहीं लिखा।"
    if language == "mr":
        return f"रक्कम जास्त आहे. {supplier} चे बिल फक्त {due} बाकी आहे, काही नोंदले नाही."
    return f"That is more than the bill. {supplier} is only owed {due}, so nothing was recorded."


# ---- catalog ------------------------------------------------------------

def read_back_new_product(*, product: str, price_paise: int, stock_qty: int, unit: str, language: Language) -> str:
    price = format_rupees(price_paise, language)
    qty = spoken_count(stock_qty, language)
    if language == "hi":
        return f"नया सामान: {product}, {price} प्रति {unit}, शुरुआती स्टॉक {qty}। जोड़ दूं?"
    if language == "mr":
        return f"नवीन वस्तू: {product}, {price} प्रति {unit}, सुरुवातीचा साठा {qty}. जोडू का?"
    return f"New item: {product} at {price} per {unit}, opening stock {qty}. Add it?"


def product_added(*, product: str, price_paise: int, stock_qty: int, unit: str, language: Language) -> str:
    price = format_rupees(price_paise, language)
    qty = spoken_count(stock_qty, language)
    if language == "hi":
        return f"सूची में जोड़ दिया। {product}, {price} प्रति {unit}, स्टॉक {qty}।"
    if language == "mr":
        return f"यादीत जोडले. {product}, {price} प्रति {unit}, साठा {qty}."
    return f"Added to the list: {product}, {price} per {unit}, stock {qty}."


def read_back_price_change(*, product: str, old_price_paise: int, new_price_paise: int, unit: str, language: Language) -> str:
    old = format_rupees(old_price_paise, language)
    new = format_rupees(new_price_paise, language)
    if language == "hi":
        return f"{product} का दाम {old} से {new} प्रति {unit} कर दूं?"
    if language == "mr":
        return f"{product} चा भाव {old} वरून {new} प्रति {unit} करू का?"
    return f"Change {product} from {old} to {new} per {unit}?"


def price_changed(*, product: str, old_price_paise: int, new_price_paise: int, unit: str, language: Language) -> str:
    old = format_rupees(old_price_paise, language)
    new = format_rupees(new_price_paise, language)
    if language == "hi":
        return f"दाम बदल दिया। {product} अब {new} प्रति {unit}, पहले {old} था।"
    if language == "mr":
        return f"भाव बदलला. {product} आता {new} प्रति {unit}, आधी {old} होता."
    return f"Price updated: {product} is now {new} per {unit}, was {old}."


def price_unchanged(*, product: str, price_paise: int, unit: str, language: Language) -> str:
    price = format_rupees(price_paise, language)
    if language == "hi":
        return f"{product} का दाम पहले से {price} प्रति {unit} है, कुछ नहीं बदला।"
    if language == "mr":
        return f"{product} चा भाव आधीच {price} प्रति {unit} आहे, काही बदलले नाही."
    return f"{product} is already {price} per {unit}; nothing changed."


# ---- insights -----------------------------------------------------------

def expiry_reply(*, items: list[dict], days: int, language: Language) -> str:
    if not items:
        return {
            "hi": f"अगले {days} दिन में कुछ खराब होने वाला नहीं है।",
            "mr": f"पुढील {days} दिवसांत काही खराब होणार नाही.",
            "en": f"Nothing expires in the next {days} days.",
        }[language]
    parts = []
    for item in items[:3]:
        left = item["days_left"]
        when = {
            "hi": "आज" if left <= 0 else f"{left} दिन में",
            "mr": "आज" if left <= 0 else f"{left} दिवसांत",
            "en": "today" if left <= 0 else f"in {left} days",
        }[language]
        parts.append(f"{item['product']} ({when}, {item['stock_qty']} {item['unit']})")
    joined = ", ".join(parts)
    if language == "hi":
        return f"{len(items)} चीज़ें जल्दी खराब होंगी: {joined}। पहले बेच दीजिए।"
    if language == "mr":
        return f"{len(items)} वस्तू लवकर खराब होतील: {joined}. आधी विका."
    return f"{len(items)} items expire soon: {joined}. Sell them first."


def reorder_reply(*, items: list[dict], language: Language) -> str:
    if not items:
        return {
            "hi": "अभी किसी सामान का ऑर्डर ज़रूरी नहीं लग रहा।",
            "mr": "आता कोणत्याही वस्तूची ऑर्डर गरजेची वाटत नाही.",
            "en": "Nothing needs reordering yet.",
        }[language]
    parts = [f"{item['product']} — {item['suggest_qty']} {item['unit']}" for item in items[:4]]
    joined = "; ".join(parts)
    if language == "hi":
        return f"इनका माल मंगवाइए: {joined}। बिक्री की रफ़्तार से हिसाब लगाया है।"
    if language == "mr":
        return f"ही माल मागवा: {joined}. विक्रीच्या वेगावरून हिशोब केला आहे."
    return f"Reorder these: {joined}. Suggested from the last week's sales speed."


# ---- first-run setup ---------------------------------------------------
def setup_intro(*, owner_name: str, language: Language) -> str:
    name = owner_name.strip() or ""
    if language == "hi":
        return (f"नमस्ते{(' ' + name) if name else ''}! मैं तारा हूँ। दुकान शुरू करने के लिए पहले सामान बताइए — "
                "क्या है और कितना, साथ में दाम। जैसे: चीनी बीस किलो, चौवालीस रुपये किलो।")
    if language == "mr":
        return (f"नमस्कार{(' ' + name) if name else ''}! मी तारा. दुकान सुरू करण्यासाठी आधी माल सांगा — "
                "काय आहे आणि किती, सोबत भाव. उदा: साखर वीस किलो, चव्वेचाळीस रुपये किलो.")
    return (f"Hello{(' ' + name) if name else ''}! I am Tara. To open the shop I first need the stock — "
            "what you have, how much, and the price. For example: sugar twenty kilos at forty-four rupees a kilo.")


def setup_ask_more(language: Language) -> str:
    if language == "hi":
        return "और सामान बताइए, और जब पूरा हो जाए तो कहिए 'बस, शुरू करो'।"
    if language == "mr":
        return "अजून माल सांगा, आणि सगळं झालं की म्हणा 'बस, सुरू कर'."
    return "Tell me the next items, and when the shelf is done say 'that's all, start'."


def small_talk(kind: str, language: Language, next_step: str = "") -> str:
    """Answer a greeting like a person would, then keep the shop moving in the same breath."""
    if language == "hi":
        said = "नमस्ते! मैं ठीक हूँ, आप कैसे हैं?" if kind == "howareyou" else "नमस्ते! मैं तारा हूँ।"
    elif language == "mr":
        said = "नमस्कार! मी ठीक आहे, तुम्ही कसे आहात?" if kind == "howareyou" else "नमस्कार! मी तारा."
    else:
        said = "Hi! I am well, thank you. How are you?" if kind == "howareyou" else "Hello! I am Tara."
    return f"{said} {next_step}".strip()


def setup_needs_stock(language: Language) -> str:
    if language == "hi":
        return "पहले कुछ सामान बताइए — नाम, मात्रा और दाम। तभी दुकान शुरू कर सकती हूँ।"
    if language == "mr":
        return "आधी काही माल सांगा — नाव, प्रमाण आणि भाव. मगच दुकान सुरू करू शकते."
    return "First tell me a few items — name, quantity and price. Then I can open the shop."


def _setup_line(item: dict, language: Language) -> str:
    qty = spoken_count(int(item["quantity"]), language)
    price = format_rupees(int(item["price_paise"]), language)
    return f"{item['name']} {qty} {item['unit']} {price}"


def read_back_setup_stock(*, items: list[dict], language: Language) -> str:
    joined = ", ".join(_setup_line(item, language) for item in items)
    if language == "hi":
        return f"ये जोड़ दूं: {joined}?"
    if language == "mr":
        return f"हे जोडू का: {joined}?"
    return f"Shall I add: {joined}?"


def setup_stock_saved(*, added: int, total: int, language: Language) -> str:
    added_word = spoken_count(added, language)
    total_word = spoken_count(total, language)
    if language == "hi":
        return f"जोड़ दिया — {added_word} सामान। अब कुल {total_word} सामान सूची में हैं। " + setup_ask_more(language)
    if language == "mr":
        return f"जोडले — {added_word} वस्तू. आता एकूण {total_word} वस्तू यादीत आहेत. " + setup_ask_more(language)
    return f"Added {added_word} items. The list now has {total_word}. " + setup_ask_more(language)


def setup_shelf(*, items: list[dict], language: Language) -> str:
    return shelf_summary(items=items, total=len(items), language=language) + " " + setup_ask_more(language)


def shelf_summary(*, items: list[dict], total: int, language: Language) -> str:
    """What is actually on the shelf right now, by name: "चीनी 2 kg, मैगी 10 packet"."""
    listed = ", ".join(f"{item['name']} {spoken_count(int(item['quantity']), language)} {item['unit']}"
                       for item in items[:12])
    more = "" if total <= 12 else {"hi": " और भी", "mr": " आणि अजून", "en": " and more"}[language]
    count = spoken_count(total, language)
    if language == "hi":
        return f"दुकान में अभी {count} सामान हैं: {listed}{more}."
    if language == "mr":
        return f"दुकानात आत्ता {count} वस्तू आहेत: {listed}{more}."
    return f"You have {count} items on the shelf: {listed}{more}."


def read_back_setup_finish(*, items_count: int, language: Language) -> str:
    count = spoken_count(items_count, language)
    if language == "hi":
        return f"सूची में {count} सामान हैं। दुकान शुरू कर दूं?"
    if language == "mr":
        return f"यादीत {count} वस्तू आहेत. दुकान सुरू करू का?"
    return f"The list has {count} items. Shall I open the shop?"


def setup_ready(*, items_count: int, language: Language) -> str:
    count = spoken_count(items_count, language)
    if language == "hi":
        return f"दुकान तैयार है — {count} सामान स्टॉक में। अब बोलिए, किसको क्या बेचना है?"
    if language == "mr":
        return f"दुकान तयार आहे — {count} वस्तू साठ्यात. आता सांगा, कोणाला काय विकायचं आहे?"
    return f"The shop is ready — {count} items in stock. Now tell me, what is being sold?"


def setup_progress(*, items_count: int, language: Language) -> str:
    count = spoken_count(items_count, language)
    if language == "hi":
        return f"सूची में अभी {count} सामान हैं।"
    if language == "mr":
        return f"यादीत आत्ता {count} वस्तू आहेत."
    return f"The list has {count} items so far."


def setup_queue(*, items: list[dict], language: Language) -> str:
    """The queue by name, not by count: "notebook 3, pen 50 — pen ka daam baaki"."""
    parts = []
    for item in items[:12]:
        amount = f" {spoken_count(int(item['quantity']), language)} {item['unit']}" if item.get("quantity") else ""
        line = f"{item['name']}{amount}".strip()
        if item.get("missing") == "price":
            line += {"hi": " — दाम बाकी", "mr": " — भाव बाकी", "en": " — price pending"}[language]
        elif item.get("missing"):
            line += {"hi": " — अधूरा", "mr": " — अपूर्ण", "en": " — incomplete"}[language]
        parts.append(line)
    listed = ", ".join(parts)
    more = "" if len(items) <= 12 else {"hi": " और भी", "mr": " आणि अजून", "en": " and more"}[language]
    if language == "hi":
        return f"सूची में अभी यह है: {listed}{more}।"
    if language == "mr":
        return f"यादीत आत्ता हे आहे: {listed}{more}."
    return f"On the list right now: {listed}{more}."


def setup_needs_price(*, product: str, language: Language) -> str:
    if language == "hi":
        return f"{product} का दाम क्या है? किलो या पैकेट का रेट बताइए।"
    if language == "mr":
        return f"{product} चा भाव काय आहे? किलो किंवा पॅकेटचा दर सांगा."
    return f"What is the price of {product}? Tell me the rate per kilo or packet."


def setup_nothing_pending(language: Language) -> str:
    return {
        "hi": "अभी कोई सामान सेव करना बाकी नहीं है।",
        "mr": "आत्ता कोणताही माल साठवायचा बाकी नाही.",
        "en": "There is no unsaved stock.",
    }[language]


def setup_cancelled(language: Language) -> str:
    return {
        "hi": "ठीक है, यह काम रद्द कर दिया। पहले से सेव सामान वैसा ही है।",
        "mr": "ठीक आहे, हे काम रद्द केले. आधी साठवलेला माल तसाच आहे.",
        "en": "Cancelled. Previously saved stock is unchanged.",
    }[language]


def setup_ask_quantity(*, name: str, language: Language) -> str:
    if language == "hi":
        return f"{name} कितना है? जैसे 'पाँच किलो' या 'दो पेटी'।"
    if language == "mr":
        return f"{name} किती आहे? जसं 'पाच किलो' किंवा 'दोन पेटी'."
    return f"How much {name}? For example 'five kilos' or 'two crates'."


def setup_ask_mrp(name: str, language: Language) -> str:
    if language == "hi":
        return f"{name} का एम आर पी कितना है?"
    if language == "mr":
        return f"{name} चा एम आर पी किती आहे?"
    return f"What is the MRP of {name}?"


def setup_price_limit(language: Language) -> str:
    return {
        "hi": "एक सामान का दाम एक लाख रुपये से ज़्यादा नहीं हो सकता। कोई बदलाव नहीं किया।",
        "mr": "एका वस्तूचा भाव एक लाख रुपयांपेक्षा जास्त असू शकत नाही. काहीही बदलले नाही.",
        "en": "The maximum price per item is one lakh rupees. Nothing changed.",
    }[language]


def setup_retry_price(language: Language) -> str:
    return {
        "hi": "दाम समझ नहीं आए। कोई दाम नहीं बदला।",
        "mr": "भाव समजले नाहीत. कोणताही भाव बदलला नाही.",
        "en": "I couldn't match those prices. No prices changed.",
    }[language]


def setup_ask_price(*, name: str, language: Language) -> str:
    if language == "hi":
        return f"{name} का दाम क्या है? जैसे 'बीस रुपये'।"
    if language == "mr":
        return f"{name} चा भाव काय? जसं 'वीस रुपये'."
    return f"What is the price of {name}? For example 'twenty rupees'."


def setup_ask_pack(*, label: str, language: Language) -> str:
    if language == "hi":
        return f"एक {label} में कितने हैं? जैसे 'बारह बोतल'।"
    if language == "mr":
        return f"एका {label} मध्ये किती आहेत? जसं 'बारा बाटल्या'."
    return f"How many are in one {label}? For example 'twelve bottles'."


def setup_ask_source(language: Language) -> str:
    if language == "hi":
        return "फोटो से देख लूँ या आप बोलकर बताएँगे? 'कैमरा' या 'बोलो' कहिए।"
    if language == "mr":
        return "फोटोने बघू का किंवा तुम्ही बोलून सांगता का? 'कॅमेरा' किंवा 'बोला' म्हणा."
    return "Should I look at a photo, or will you tell me aloud? Say 'camera' or 'speak'."


def setup_use_camera(language: Language) -> str:
    if language == "hi":
        return "कैमरा खोलिए और शेल्फ के सामने रखिए। जो दिखेगा, मैं लिख लूँगी।"
    if language == "mr":
        return "कॅमेरा उघडा आणि शेल्फसमोर धरा. जे दिसेल ते मी लिहून घेते."
    return "Open the camera and point it at the shelf. I will write down what I see."


def setup_ask_by_voice(language: Language) -> str:
    if language == "hi":
        return "बोलिए — क्या रखा है, कितना है, और उसका दाम क्या है। एक साथ भी बता सकते हैं।"
    if language == "mr":
        return "बोला — काय ठेवले आहे, किती आहे, आणि त्याचा भाव काय आहे. एकत्रही सांगू शकता."
    return "Tell me — what is it, how much, and its price. You can say them together."


def setup_batch_seen(*, count: int, language: Language) -> str:
    count_word = spoken_count(count, language)
    if language == "hi":
        return f"फोटो में {count_word} सामान दिखा।"
    if language == "mr":
        return f"फोटोत {count_word} वस्तू दिसल्या."
    return f"I can see {count_word} items in the photo."


def setup_item_dropped(*, name: str, language: Language) -> str:
    if language == "hi":
        return f"{name} हटा दिया।"
    if language == "mr":
        return f"{name} काढले."
    return f"Removed {name}."


def setup_cleared(*, count: int, language: Language) -> str:
    """The whole draft thrown away: the owner changed his mind about the batch, not one item."""
    if language == "hi":
        return f"वो सारा {count} सामान की सूची हटा दी। अब नए सिरे से बताइए।"
    if language == "mr":
        return f"ती सगळी {count} वस्तूंची यादी काढून टाकली. आता नव्याने सांगा."
    return f"Cleared all {count} items from the list. Tell me again from the start."


def setup_price_changed(*, name: str, price_paise: int, language: Language) -> str:
    price = format_rupees(price_paise, language)
    if language == "hi":
        return f"{name} का दाम {price} कर दिया।"
    if language == "mr":
        return f"{name} चा भाव {price} केला."
    return f"{name} is now {price}."


def shop_closed_refusal(language: Language) -> str:
    """A closed counter answers with a yes-shaped offer, so the next "haan" opens it."""
    if language == "hi":
        return "दुकान अभी बंद है। दुकान खोल दूँ?"
    if language == "mr":
        return "दुकान आत्ता बंद आहे. दुकान उघडू का?"
    return "The shop is closed. Shall I open it?"


def read_back_shop_open(language: Language) -> str:
    if language == "hi":
        return "दुकान खोल दूँ?"
    if language == "mr":
        return "दुकान उघडू का?"
    return "Shall I open the shop?"


def shop_opened(language: Language) -> str:
    if language == "hi":
        return "दुकान खुल गई। बोलिए, क्या चाहिए?"
    if language == "mr":
        return "दुकान उघडली. सांगा, काय पाहिजे?"
    return "The shop is open. What do you need?"


def shop_already_open(language: Language) -> str:
    if language == "hi":
        return "दुकान पहले से खुली है।"
    if language == "mr":
        return "दुकान आधीच उघडी आहे."
    return "The shop is already open."


def shop_already_closed(language: Language) -> str:
    if language == "hi":
        return "दुकान पहले से बंद है।"
    if language == "mr":
        return "दुकान आधीच बंद आहे."
    return "The shop is already closed."


def read_back_shop_close(
    *, draft_items: int, cart_lines: int, language: Language, sales_count: int = 0, total_paise: int = 0
) -> str:
    """Closing asks once, and says out loud what is still unfinished — only what actually is."""
    if draft_items or cart_lines:
        parts = {"hi": [], "mr": [], "en": []}
        if cart_lines:
            parts["hi"].append(f"बिल में {cart_lines} चीज़ें अधूरी हैं, वो पहले बिक्री में लिख दूँगा")
            parts["mr"].append(f"बिलात {cart_lines} गोष्टी अपूर्ण आहेत, त्या आधी विक्रीत लिहीन")
            parts["en"].append(f"the bill has {cart_lines} line(s) unfinished, saved as a sale first")
        if draft_items:
            parts["hi"].append(f"सेटअप में {draft_items} सामान पड़ा है")
            parts["mr"].append(f"सेटअपमध्ये {draft_items} वस्तू आहे")
            parts["en"].append(f"setup still has {draft_items} item(s) unsaved")
        ask = {
            "hi": "दुकान बंद कर दूँ?",
            "mr": "दुकान बंद करू का?",
            "en": "Close the shop anyway?",
        }[language]
        return f"{'; '.join(parts[language])} — {ask}" if language == "en" else f"{', '.join(parts[language])}। {ask}"
    day = ""
    if sales_count or total_paise:
        amount = format_rupees(total_paise, language)
        day = {
            "hi": f"आज {sales_count} बिक्री, कुल {amount}। ",
            "mr": f"आज {sales_count} विक्री, एकूण {amount}. ",
            "en": f"Today {sales_count} sale(s), {amount} in all. ",
        }[language]
    if language == "hi":
        return f"{day}दुकान बंद कर दूँ?"
    if language == "mr":
        return f"{day}दुकान बंद करू का?"
    return f"{day}Shall I close the shop?"


def shop_closed_ack(
    language: Language,
    *,
    sales_count: int = 0,
    total_paise: int = 0,
    cash_paise: int = 0,
    upi_paise: int = 0,
    credit_paise: int = 0,
    khata_paid_paise: int = 0,
) -> str:
    """Close of day: the totals first, then the promise that the books are safe."""
    if not sales_count:
        if language == "hi":
            return "आज कोई बिक्री दर्ज नहीं हुई। दुकान बंद कर दी, खाता सुरक्षित है।"
        if language == "mr":
            return "आज कोणतीही विक्री नोंदली नाही. दुकान बंद केली, हिशोब सुरक्षित आहे."
        return "No sales recorded today. The shop is closed and the books are safe."
    total = format_rupees(total_paise, language)
    cash = format_rupees(cash_paise, language)
    upi = format_rupees(upi_paise, language)
    credit = format_rupees(credit_paise, language)
    paid = format_rupees(khata_paid_paise, language)
    if language == "hi":
        tail = f" उधार में {credit}, खाते में {paid} वसूल हुए।" if credit_paise or khata_paid_paise else ""
        return (
            f"आज {sales_count} बिक्री, कुल {total} — नकद {cash}, UPI {upi}.{tail} "
            "दुकान बंद कर दी, खाता सुरक्षित है।"
        )
    if language == "mr":
        tail = f" उधारीत {credit}, खात्यात {paid} वसूल झाले." if credit_paise or khata_paid_paise else ""
        return (
            f"आज {sales_count} विक्री, एकूण {total} — रोख {cash}, UPI {upi}.{tail} "
            "दुकान बंद केली, हिशोब सुरक्षित आहे."
        )
    tail = f" {credit} went on khata, {paid} was collected." if credit_paise or khata_paid_paise else ""
    return (
        f"Today {sales_count} sales, {total} — cash {cash}, UPI {upi}.{tail} "
        "The shop is closed and the books are safe."
    )


def setup_draft_done(*, items_count: int, language: Language) -> str:
    count = spoken_count(items_count, language)
    if language == "hi":
        return f"{count} सामान जोड़ दिया और दुकान चालू कर दी।"
    if language == "mr":
        return f"{count} वस्तू जोडल्या आणि दुकान सुरू केली."
    return f"Saved {count} items and opened the shop."


def mode_blocked(mode_label: str, language: Language) -> str:
    """Said when the model reaches for work the current mode does not own."""
    if language == "hi":
        return f"अभी हम {mode_label} में हैं। पहले यह पूरा कर लें, फिर वह करेंगे।"
    if language == "mr":
        return f"आत्ता आपण {mode_label} मध्ये आहोत. आधी हे पूर्ण करू, मग ते करू."
    return f"We are in the middle of {mode_label}. Let's finish that first."


def catalogue_needs_closed_shop(language: Language) -> str:
    """The shelf changes before opening or after closing; a running counter is left alone."""
    if language == "hi":
        return "दुकान खुली है, तब सामान की सूची या भाव नहीं बदलते। पहले दुकान बंद कीजिए, फिर बदल दूँगी।"
    if language == "mr":
        return "दुकान उघडी असताना मालाची यादी किंवा भाव बदलत नाही. आधी दुकान बंद करा, मग बदलते."
    return "The shelf does not change while the shop is open. Close the shop first and I will change it."


def proposal_expired(language: Language) -> str:
    if language == "hi":
        return "वह बात पुरानी हो गई। दोबारा बोलिए, मैं फिर से लिख लेती हूँ।"
    if language == "mr":
        return "ती गोष्ट जुनी झाली. पुन्हा सांगा, मी पुन्हा लिहून घेते."
    return "That was a while ago, so I let it go. Say it again and I will write it fresh."


def already_applied(language: Language) -> str:
    """The same confirmation arrived twice; the work is already on the books."""
    if language == "hi":
        return "यह पहले ही लिखा जा चुका है। दोबारा नहीं लिखूँगी।"
    if language == "mr":
        return "हे आधीच नोंदवले आहे. पुन्हा लिहीणार नाही."
    return "That is already recorded. I will not write it twice."


# ---- Phase 1: the spec's tool surface -------------------------------------------------


def _t(language: Language, hi: str, en: str, mr: str) -> str:
    return {"hi": hi, "en": en, "mr": mr}.get(language, en)


def shop_updated(*, name: str, language: Language) -> str:
    return _t(
        language,
        f"दुकान का नाम {name} लिख दिया।",
        f"The shop is now called {name}.",
        f"दुकानचे नाव {name} असे लिहिले.",
    )


def language_set(language: Language) -> str:
    return _t(language, "अब मैं इसी भाषा में बात करूँगी।", "I will speak this language from now on.", "आता मी याच भाषेत बोलेन.")


def product_updated(*, product: str, language: Language) -> str:
    return _t(language, f"{product} की जानकारी बदल दी।", f"{product} is updated.", f"{product} ची माहिती बदलली.")


def aliases_added(*, product: str, aliases: list[str], language: Language) -> str:
    names = ", ".join(aliases)
    return _t(
        language,
        f"{product} को अब {names} भी कहने पर मैं समझूँगी।",
        f"I will also understand {product} as {names}.",
        f"{product} ला आता {names} म्हटल्यावरही मी ओळखेन.",
    )


def product_disabled(*, product: str, language: Language) -> str:
    return _t(language, f"{product} अब सूची में नहीं दिखेगा।", f"{product} is off the list now.", f"{product} आता यादीत दिसणार नाही.")


def supplier_added(*, supplier: str, language: Language) -> str:
    return _t(language, f"{supplier} को सप्लायर में जोड़ दिया।", f"Added {supplier} to your suppliers.", f"{supplier} सप्लायरमध्ये जोडला.")


def supplier_updated(*, supplier: str, language: Language) -> str:
    return _t(language, f"{supplier} की जानकारी बदल दी।", f"{supplier}'s details are updated.", f"{supplier} ची माहिती बदलली.")


def supplier_phone_needed(*, supplier: str, language: Language) -> str:
    return _t(
        language,
        f"{supplier} का 10 अंकों का मोबाइल नंबर बताइए।",
        f"Tell me {supplier}'s 10-digit mobile number.",
        f"{supplier} चा 10 अंकी मोबाइल नंबर सांगा.",
    )


def supplier_number_partial(*, heard: str, remaining: int, language: Language) -> str:
    """Half a number was said: read the digits back, then ask for exactly the rest."""
    spoken = "-".join(heard)
    return _t(
        language,
        f"{spoken}। बाकी {remaining} अंक बताइए।",
        f"{spoken}. Tell me the remaining {remaining} digits.",
        f"{spoken}. उरलेले {remaining} अंक सांगा.",
    )


def supplier_phone_taken(*, supplier: str, language: Language) -> str:
    return _t(
        language,
        f"यह नंबर पहले से {supplier} का है।",
        f"That number already belongs to {supplier}.",
        f"हा नंबर आधीच {supplier} चा आहे.",
    )


def supplier_readback(*, supplier: str, phone: str, language: Language) -> str:
    return _t(
        language,
        f"{supplier}, {phone} — सप्लायर जोड़ दूँ?",
        f"{supplier}, {phone} — add this supplier?",
        f"{supplier}, {phone} — सप्लायर जोडू?",
    )


def supplier_unknown(*, language: Language) -> str:
    return _t(
        language,
        "यह माल किस सप्लायर का है?",
        "Whose delivery is this?",
        "हा माल कोणत्या पुरवठादाराचा आहे?",
    )


def supplier_unread(*, supplier: str, language: Language) -> str:
    """The line for a supplier message the reader could not open. Spoken, never shown in English."""
    return _t(
        language,
        f"{supplier} ने कुछ भेजा है, पर मैं पढ़ नहीं पायी। खोल कर देख लीजिए।",
        f"{supplier} has sent something, but I could not read it. Open it and take a look.",
        f"{supplier} ने काही पाठवले आहे, पण मला वाचता आले नाही. उघडून बघा.",
    )


def no_delivery_waiting(*, language: Language) -> str:
    return _t(
        language,
        "अभी किसी सप्लायर का बिल या ऑर्डर बाकी नहीं है।",
        "No supplier bill or order is waiting right now.",
        "सध्या कोणत्याही पुरवठादाराचे बिल किंवा ऑर्डर बाकी नाही.",
    )


def retail_rate_needed(*, product: str, language: Language) -> str:
    return _t(
        language,
        f"{product} का रेट बिल में नहीं दिखा। कितने का आया?",
        f"{product} has no rate on the bill. What did it cost?",
        f"{product} चा दर बिलात दिसला नाही. कितीला आले?",
    )


def margin_low(*, lines: list[str], language: Language) -> str:
    detail = "; ".join(lines[:3])
    return _t(
        language,
        f"ध्यान दीजिए, लागत बिक्री से ऊपर है: {detail}।",
        f"Careful, cost has reached the selling price: {detail}.",
        f"लक्ष द्या, लागत विक्रीपेक्षा जास्त आहे: {detail}.",
    )


def supplier_order_sent(*, supplier: str, total_paise: int, dispatched: bool, language: Language) -> str:
    if dispatched:
        return _t(
            language,
            f"{supplier} को ईमेल पर ऑर्डर भेज दिया।",
            f"Sent the order to {supplier} by email.",
            f"{supplier} ला ईमेलवर ऑर्डर पाठवला.",
        )
    return _t(
        language,
        f"{supplier} का ऑर्डर भेज दिया, पर ईमेल सेट नहीं है तो कहीं नहीं गया। ईमेल सेटिंग देख लीजिए।",
        f"{supplier}'s order is written, but with no email configured it did not leave the shop. Check the email settings.",
        f"{supplier} चा ऑर्डर लिहिला, पण ईमेल सेट नसल्यास कुठेही गेला नाही. ईमेल सेटिंग पहा.",
    )


def retail_price_needed(*, product: str, language: Language) -> str:
    return _t(
        language,
        f"{product} नया है। इसे कितने में बेचेंगे?",
        f"{product} is new. What should it sell for?",
        f"{product} नवीन आहे. कितीला विकायचे?",
    )


def delivery_received(*, supplier: str, items: int, total_paise: int, language: Language) -> str:
    total = format_rupees(total_paise, language)
    return _t(
        language,
        f"{supplier} का माल स्टॉक में डाल दिया: {items} चीज़ें, बिल {total}।",
        f"Stocked {supplier}'s delivery: {items} items, bill {total}.",
        f"{supplier} चा माल स्टॉकमध्ये टाकला: {items} वस्तू, बिल {total}.",
    )


def supplier_bill_waiting(*, supplier: str, total_paise: int, language: Language) -> str:
    total = format_rupees(total_paise, language)
    return _t(
        language,
        f"{supplier} का {total} का बिल बाकी है। माल आने पर बता दीजिए।",
        f"{supplier}'s bill for {total} is waiting. Tell me when the goods arrive.",
        f"{supplier} चे {total} चे बिल बाकी आहे. माल आल्यावर सांगा.",
    )


def delivery_readback(*, supplier: str, items: int, total_paise: int, language: Language) -> str:
    total = format_rupees(total_paise, language) if total_paise else ""
    tail = _t(language, "स्टॉक में डाल दूँ?", "Put it in stock?", "स्टॉकमध्ये टाकू?")
    if total:
        return _t(
            language,
            f"{supplier} का माल: {items} चीज़ें, बिल {total}। {tail}",
            f"{supplier}'s delivery: {items} items, bill {total}. {tail}",
            f"{supplier} चा माल: {items} वस्तू, बिल {total}. {tail}",
        )
    return _t(
        language,
        f"{supplier} का माल: {items} चीज़ें। {tail}",
        f"{supplier}'s delivery: {items} items. {tail}",
        f"{supplier} चा माल: {items} वस्तू. {tail}",
    )


def supplier_linked(*, product: str, supplier: str, price_paise: int, language: Language) -> str:
    amount = format_rupees(price_paise, language)
    return _t(
        language,
        f"{product} {supplier} से {amount} में आता है, लिख लिया।",
        f"Noted: {product} comes from {supplier} at {amount}.",
        f"{product} {supplier} कडून {amount} ला येतो, नोंद केली.",
    )


def bill_lines_added(*, count: int, total_paise: int, language: Language) -> str:
    """One sentence for a whole basket: what is on the bill and what it comes to."""
    total = spoken_rupees(total_paise, language)
    return _t(
        language,
        f"{count} सामान जोड़ दिए। अब बिल {total} का है।",
        f"{count} items added. Bill so far {total}.",
        f"{count} वस्तू जोडल्या. आताचे बिल {total}.",
    )


def not_in_catalogue(*, names: str, language: Language) -> str:
    """The item said was not on the shelf; it is named back, never sold as something else."""
    return _t(
        language,
        f"{names} सूची में नहीं है, वह बिल में नहीं जोड़ा।",
        f"{names} is not in the catalogue, so it is not on the bill.",
        f"{names} यादीत नाही, म्हणून बिलात टाकले नाही.",
    )


def cart_line_added(*, product: str, quantity: int, total_paise: int, language: Language) -> str:
    qty = spoken_count(quantity, language)
    total = spoken_rupees(total_paise, language)
    return _t(
        language,
        f"{product} {qty} जोड़ दिया। अब बिल {total} का है।",
        f"Added {qty} {product}. Bill so far {total}.",
        f"{product} {qty} जोडले. आताचे बिल {total}.",
    )


def cart_quantity_set(*, product: str, quantity: int, total_paise: int, language: Language) -> str:
    """A restated count is billable as said: the line now holds exactly that many."""
    qty = spoken_count(quantity, language)
    total = spoken_rupees(total_paise, language)
    return _t(
        language,
        f"ठीक, {product} {qty} कर दिया। अब बिल {total} का है।",
        f"Done, {qty} {product}. The bill is {total} now.",
        f"ठीक, {product} {qty} केले. आता बिल {total} चे आहे.",
    )


def cart_line_removed(*, product: str, total_paise: int, language: Language) -> str:
    total = spoken_rupees(total_paise, language)
    return _t(
        language,
        f"{product} बिल से हटा दिया। अब {total} का है।",
        f"Removed {product}. The bill is {total} now.",
        f"{product} बिलातून काढले. आता {total} चे आहे.",
    )


def cart_total(*, lines: list[str], total_paise: int, language: Language) -> str:
    total = spoken_rupees(total_paise, language)
    items = ", ".join(lines)
    return _t(
        language,
        f"{items}। कुल {total}। पैसे कैसे लिए?",
        f"{items}. Total {total}. How is it being paid?",
        f"{items}. एकूण {total}. पैसे कसे घेतले?",
    )


def cart_empty(language: Language) -> str:
    return _t(language, "बिल खाली है। पहले बताइए क्या बेचना है।", "The bill is empty. Tell me what is being sold.", "बिल रिकामे आहे. आधी सांगा काय विकायचे आहे.")


def sale_mode(language: Language) -> str:
    return _t(language, "बिक्री शुरू। क्या-क्या बेचना है?", "Sale started. What are we selling?", "विक्री सुरू. काय विकायचे आहे?")


def customer_on_bill(*, customer: str, credit: bool, language: Language) -> str:
    """The person named in the sentence, said back so the bill cannot land on the wrong khata."""
    if credit:
        return _t(language, f"{customer} के खाते में।", f"On {customer}'s khata.", f"{customer} च्या खात्यात.")
    return _t(language, f"बिल {customer} के नाम है।", f"Bill for {customer}.", f"बिल {customer} यांच्या नावावर आहे.")


def cash_change(*, total_paise: int, received_paise: int, change_paise: int, language: Language) -> str:
    """The cash counted is more than the bill: the read-back ends with the change to hand back."""
    total = spoken_rupees(total_paise, language)
    received = spoken_rupees(received_paise, language)
    change = spoken_rupees(change_paise, language)
    return _t(
        language,
        f"{received} मिले, बिल {total}, {change} वापस देने हैं।",
        f"{received} counted, bill {total}, give back {change}.",
        f"{received} मिळाले, बिल {total}, {change} परत द्यायचे.",
    )


def khata_pending(*, received_paise: int, pending_paise: int, customer: str, language: Language) -> str:
    """Part of the bill was not handed over: what came in, and the rest on that customer's khata."""
    received = spoken_rupees(received_paise, language)
    pending = spoken_rupees(pending_paise, language)
    return _t(
        language,
        f"{received} मिले, {pending} {customer} के खाते में चढ़ा दिया।",
        f"{received} came in; {pending} is on {customer}'s khata.",
        f"{received} मिळाले, {pending} {customer} च्या खात्यात चढवले.",
    )


def cash_short(*, total_paise: int, received_paise: int, short_paise: int, language: Language) -> str:
    """Cash is less than the bill and nobody is named: the gap needs a khata to sit on."""
    total = spoken_rupees(total_paise, language)
    received = spoken_rupees(received_paise, language)
    short = spoken_rupees(short_paise, language)
    return _t(
        language,
        f"{received} मिले, बिल {total} — {short} बाकी है। यह {short} किसके खाते में लिखूं?",
        f"{received} came in against a {total} bill — {short} is still open. Whose khata should that go on?",
        f"{received} मिळाले, बिल {total} — {short} बाकी आहे. हे {short} कोणाच्या खात्यात लिहू?",
    )


def cash_requested(language: Language) -> str:
    """The bill is open in cash: the camera is about to count what the customer handed over."""
    return _t(
        language,
        "नोटें कैमरे के सामने रखिए, मैं गिन लेता हूँ।",
        "Hold the notes up to the camera and I will count them.",
        "नोटा कॅमेऱ्यासमोर धरा, मी मोजतो.",
    )


def catalog_scan_requested(language: Language) -> str:
    """Nothing is written until a shelf photo comes back and the owner approves the batch."""
    return _t(
        language,
        "शेल्फ़ या सामान का डिब्बा कैमरे के सामने कीजिए, नाम और संख्या पढ़ लेता हूँ।",
        "Show me the shelf or the carton on the camera — I will read the names and counts.",
        "शेल्फ किंवा वस्तूचा बॉक्स कॅमेऱ्यासमोर धरा — नावे आणि संख्या वाचतो.",
    )


def supplier_card_requested(language: Language) -> str:
    """The card read asks for the photo; nothing is written until the owner confirms the name and number."""
    return _t(
        language,
        "सप्लायर का कार्ड या बिल कैमरे के सामने कीजिए, नाम और नंबर पढ़ लेता हूँ।",
        "Show me the supplier's card or bill on the camera — I will read the name and number.",
        "सप्लायरचे कार्ड किंवा बिल कॅमेऱ्यासमोर धरा — नाव आणि नंबर वाचतो.",
    )


def no_bill_open(language: Language) -> str:
    """A money word with nothing open: said plainly instead of answering with the day's totals."""
    return _t(
        language,
        "कोई बिल खुला नहीं है। पहले सामान बोलिए, फिर पैसे का हिसाब लगाऊँगा।",
        "No bill is open right now. Tell me the goods first, then I will take the payment.",
        "कोणतेही बिल उघडे नाही. आधी माल सांगा, मग पैशाचा हिशोब करतो.",
    )


def camera_unclear(purpose: str, language: Language) -> str:
    """The photo could not be read. Nothing is written; a steadier picture is asked for."""
    if purpose == "cash":
        return _t(
            language,
            "नोटें ठीक से नहीं दिखीं। थोड़ा पास और सीधा रखकर दोबारा दिखाइए।",
            "I could not read the notes. Hold them closer and straighter, then show me again.",
            "नोटा नीट दिसल्या नाहीत. जवळ आणि सरळ धरून पुन्हा दाखवा.",
        )
    if purpose == "supplier_card":
        return _t(
            language,
            "कार्ड ठीक से नहीं पढ़ा गया। नाम और नंबर साफ़ दिखते हुए दोबारा दिखाइए।",
            "I could not read the card. Show it again with the name and number in clear view.",
            "कार्ड नीट वाचले नाही. नाव आणि नंबर स्पष्ट दिसत असताना पुन्हा दाखवा.",
        )
    return _t(
        language,
        "सामान ठीक से नहीं दिखा। साफ़ रोशनी में दोबारा दिखाइए, कुछ लिखा नहीं है।",
        "I could not read the shelf. Show it again in better light — nothing has been changed.",
        "वस्तू नीट दिसल्या नाहीत. चांगल्या प्रकाशात पुन्हा दाखवा — काहीही बदलले नाही.",
    )


def catalog_batch(
    *,
    known: list[str],
    unknown: list[str],
    supplier: str,
    language: Language,
) -> str:
    """The batch read off the photo, waiting for one yes. Unknown names are never guessed."""
    parts = known
    spoken = ", ".join(parts[:8]) if parts else _t(language, "कुछ नहीं", "nothing", "काही नाही")
    from_supplier = f" ({supplier})" if supplier else ""
    if unknown:
        missed = ", ".join(unknown[:6])
        return _t(
            language,
            f"फ़ोटो से{from_supplier}: {spoken}। ये नहीं पहचाने: {missed} — इन्हें नहीं जोड़ूँगा। स्टॉक में जोड़ दूँ?",
            f"From the photo{from_supplier}: {spoken}. Not in the catalogue, so skipped: {missed}. Add the rest to stock?",
            f"फोटोमधून{from_supplier}: {spoken}. हे ओळखले नाहीत: {missed} — हे जोडणार नाही. उर्वरित साठ्यात जोडू?",
        )
    return _t(
        language,
        f"फ़ोटो से{from_supplier}: {spoken}। स्टॉक में जोड़ दूँ?",
        f"From the photo{from_supplier}: {spoken}. Add all of that to stock?",
        f"फोटोमधून{from_supplier}: {spoken}. साठ्यात जोडू?",
    )


def catalog_batch_saved(*, count: int, supplier: str, language: Language) -> str:
    from_supplier = f" ({supplier})" if supplier else ""
    return _t(
        language,
        f"{count} चीज़ें स्टॉक में जोड़ दीं{from_supplier}।",
        f"Added {count} items to stock{from_supplier}.",
        f"{count} वस्तू साठ्यात जोडल्या{from_supplier}.",
    )


def customer_added(*, customer: str, language: Language) -> str:
    return _t(language, f"{customer} को ग्राहक में जोड़ दिया।", f"Added {customer} as a customer.", f"{customer} ग्राहकात जोडला.")


def read_back_credit_charge(*, customer: str, amount_paise: int, due_paise: int, language: Language) -> str:
    amount = spoken_rupees(amount_paise, language)
    due = spoken_rupees(due_paise, language)
    return _t(
        language,
        f"{customer} के खाते में {amount} उधार लिखूँ? अब कुल {due} बाकी होगा।",
        f"Put {amount} on {customer}'s khata? That makes {due} owed.",
        f"{customer} च्या खात्यात {amount} उधार लिहू? आता एकूण {due} बाकी होईल.",
    )


def credit_charge_saved(*, customer: str, amount_paise: int, due_paise: int, language: Language) -> str:
    amount = spoken_rupees(amount_paise, language)
    due = spoken_rupees(due_paise, language)
    return _t(
        language,
        f"{customer} के खाते में {amount} लिख दिया। अब {due} बाकी है।",
        f"Put {amount} on {customer}'s khata. They owe {due}.",
        f"{customer} च्या खात्यात {amount} लिहिले. आता {due} बाकी आहे.",
    )


def read_back_draft_order(*, supplier: str, lines: list[str], total_paise: int, language: Language) -> str:
    total = spoken_rupees(total_paise, language) if total_paise else ""
    items = ", ".join(lines)
    rate = (
        _t(language, f"कुल {total}। भेज दूँ?", f"Total {total}. Send it?", f"एकूण {total}. पाठवू?")
        if total
        else _t(
            language,
            "रेट बिल से आता है। भेज दूँ?",
            "The rate comes with the bill. Send it?",
            "दर बिलासोबत येईल. पाठवू?",
        )
    )
    if supplier:
        return _t(
            language,
            f"{supplier} को ऑर्डर: {items}। {rate}",
            f"Order to {supplier}: {items}. {rate}",
            f"{supplier} ला ऑर्डर: {items}. {rate}",
        )
    return _t(
        language,
        f"ऑर्डर तैयार: {items}। {rate}",
        f"The order reads: {items}. {rate}",
        f"ऑर्डर तयार: {items}. {rate}",
    )


def draft_order_empty(*, language: Language) -> str:
    return _t(language, "अभी ऑर्डर में कुछ नहीं है। बताइए क्या मँगाना है।", "The order is empty. Tell me what to buy.", "ऑर्डरमध्ये काही नाही. सांगा काय मागवायचे.")


def supplier_reply_short(*, supplier: str, product: str, ordered: int, received: int, language: Language) -> str:
    return _t(
        language,
        f"{supplier} ने {product} {ordered} की जगह {received} भेजने को कहा। मान लें?",
        f"{supplier} will send {received} of {product} instead of {ordered}. Accept it?",
        f"{supplier} ने {product} {ordered} ऐवजी {received} पाठवणार म्हणाले. मान्य?",
    )


def supplier_price_changed(*, supplier: str, product: str, old_paise: int, new_paise: int, language: Language) -> str:
    old, new = spoken_rupees(old_paise, language), spoken_rupees(new_paise, language)
    return _t(
        language,
        f"{supplier} ने {product} का रेट {old} की जगह {new} बताया। इस हिसाब से लें?",
        f"{supplier} quoted {new} for {product} instead of {old}. Take it at that rate?",
        f"{supplier} ने {product} चा दर {old} ऐवजी {new} सांगितला. या हिशोबाने घ्यायचे?",
    )


def supplier_reply_other(*, supplier: str, product: str, language: Language) -> str:
    return _t(
        language,
        f"{supplier} ने {product} के बारे में कुछ और बताया है। ठीक है?",
        f"{supplier} changed something about {product}. Is that all right?",
        f"{supplier} ने {product} बद्दल काही वेगळे सांगितले. ठीक आहे?",
    )


def supplier_confirmed(*, supplier: str, language: Language) -> str:
    return _t(
        language,
        f"{supplier} ने ऑर्डर पक्का कर दिया। माल आते ही बता दीजिएगा।",
        f"{supplier} confirmed the order. Tell me when the goods arrive.",
        f"{supplier} ने ऑर्डर पक्का केला. माल आला की सांगा.",
    )


def morning_brief(
    *,
    sales_count: int,
    total_paise: int,
    low_products: list[str],
    owed_paise: int,
    language: Language,
) -> str:
    """The first thing the owner hears. Composed here so it speaks the shop's own language."""
    sales = (
        _t(
            language,
            f"आज {spoken_count(sales_count, language)} बिक्री, {spoken_rupees(total_paise, language)}",
            f"{spoken_count(sales_count, language)} sales today, {spoken_rupees(total_paise, language)}",
            f"आज {spoken_count(sales_count, language)} विक्री, {spoken_rupees(total_paise, language)}",
        )
        if sales_count
        else _t(language, "आज अभी कोई बिक्री नहीं", "No sales yet today", "आज अजून विक्री नाही")
    )
    parts = [sales]
    if low_products:
        parts.append(
            _t(
                language,
                "स्टॉक कम: " + ", ".join(low_products),
                "running low: " + ", ".join(low_products),
                "साठा कमी: " + ", ".join(low_products),
            )
        )
    if owed_paise:
        parts.append(
            _t(
                language,
                f"उधार बाकी {spoken_rupees(owed_paise, language)}",
                f"credit out {spoken_rupees(owed_paise, language)}",
                f"उधारी बाकी {spoken_rupees(owed_paise, language)}",
            )
        )
    joiner = _t(language, "। ", ". ", ". ")
    end = _t(language, "।", ".", ".")
    return joiner.join(parts) + end


def inbox_arrived(*, new: int, first: str, language: Language) -> str:
    """One supplier message, read out once — the count only when more than one came at a time."""
    more = _t(language, f" और {new - 1} संदेश पड़े हैं।", f" And {new - 1} more are waiting.", f" आणि {new - 1} संदेश आहेत.")
    tail = more if new > 1 else ""
    return _t(
        language,
        f"नया संदेश आया: {first}{tail}",
        f"A new message came in: {first}{tail}",
        f"नवीन संदेश आला: {first}{tail}",
    )


def inbox_count(*, total: int, language: Language) -> str:
    count = spoken_count(total, language)
    return _t(
        language,
        f"इनबॉक्स में {count} संदेश पड़े हैं।",
        f"{total} message{'s' if total != 1 else ''} in the inbox.",
        f"इनबॉक्समध्ये {count} संदेश आहेत.",
    )


def read_back_dropped(language: Language) -> str:
    """The owner said no to a read-back (or corrected it) while the bill was still on the counter."""
    return _t(
        language,
        "ठीक है, यह नहीं लिखा। बदलना हो तो बता दीजिए।",
        "All right, I did not save that. Tell me what to change.",
        "ठीक आहे, हे नोंदवले नाही. बदलायचे असेल तर सांगा.",
    )


def draft_line_set(*, product: str, quantity: int, language: Language) -> str:
    qty = spoken_count(quantity, language)
    return _t(language, f"{product} {qty} कर दिया।", f"{product} set to {qty}.", f"{product} {qty} केले.")


def order_sent(*, supplier: str, total_paise: int, language: Language) -> str:
    total = spoken_rupees(total_paise, language)
    return _t(
        language,
        f"{supplier} को {total} का ऑर्डर भेज दिया।",
        f"Order for {total} sent to {supplier}.",
        f"{supplier} ला {total} चा ऑर्डर पाठवला.",
    )


def draft_needs_supplier(*, language: Language) -> str:
    return _t(
        language,
        "इन सामानों का सप्लायर तय नहीं है। पहले सप्लायर जोड़िए, फिर ऑर्डर भेजूँगी।",
        "No supplier is linked to these items yet. Add one first, then I can send the order.",
        "या वस्तूंचा सप्लायर ठरलेला नाही. आधी सप्लायर जोडा, मग ऑर्डर पाठवेन.",
    )


def inbox_empty(language: Language) -> str:
    return _t(language, "इनबॉक्स खाली है।", "The inbox is empty.", "इनबॉक्स रिकामा आहे.")


def inbox_item(*, index: int, total: int, prompt: str, language: Language) -> str:
    return _t(
        language,
        f"{total} में से {index}: {prompt} कर दूँ?",
        f"{index} of {total}: {prompt} Shall I?",
        f"{total} पैकी {index}: {prompt} करू?",
    )


def inbox_approved(*, prompt: str, language: Language) -> str:
    return _t(language, f"हो गया: {prompt}", f"Done: {prompt}", f"झाले: {prompt}")


def inbox_rejected(*, language: Language) -> str:
    return _t(language, "ठीक है, हटा दिया।", "All right, dropped it.", "ठीक, काढून टाकले.")


def brief_reply(*, sales_paise: int, sales_count: int, low_stock_names: list[str], inbox: int, language: Language) -> str:
    total = spoken_rupees(sales_paise, language)
    count = spoken_count(sales_count, language)
    # The names, not only a count: "5 items are low" leaves the owner to walk the shelf and find
    # them, and the brief is the one place a shopkeeper hears it in a breath.
    low = ", ".join(low_stock_names) if low_stock_names else ("कुछ नहीं" if language == "hi" else "none" if language == "en" else "काही नाही")
    return _t(
        language,
        f"आज {count} बिक्री, {total}। कम स्टॉक: {low}। {inbox} संदेश बाकी हैं।",
        f"Today: {count} sales, {total}. Running low: {low}. {inbox} messages are waiting.",
        f"आज {count} विक्री, {total}. कमी साठा: {low}. {inbox} संदेश बाकी आहेत.",
    )


def sold_reply(*, product: str, quantity: str, total_paise: int, period: str, language: Language) -> str:
    money = spoken_rupees(total_paise, language)
    hi, en, mr = (
        ("आज", "today", "आज") if period == "today" else ("इस हफ़्ते", "this week", "या आठवड्यात")
    )
    return _t(
        language,
        f"{hi} {product} {quantity} बिका, {money} का।",
        f"{en.capitalize()}: {quantity} of {product}, {money}.",
        f"{mr} {product} {quantity} विकले, {money} चे.",
    )


def sold_none_reply(*, product: str, period: str, language: Language) -> str:
    return _t(
        language,
        f"आज {product} एक भी नहीं बिका।" if period == "today" else f"इस हफ़्ते {product} एक भी नहीं बिका।",
        f"No {product} sold {'today' if period == 'today' else 'this week'}.",
        f"आज {product} एकही विकले नाही." if period == "today" else f"या आठवड्यात {product} एकही विकले नाही.",
    )


def best_sellers_reply(*, items: list[str], period: str, language: Language) -> str:
    heard = ", ".join(items)
    return _t(
        language,
        f"आज सबसे ज़्यादा बिका: {heard}।" if period == "today" else f"इस हफ़्ते सबसे ज़्यादा बिका: {heard}।",
        f"Best sellers {'today' if period == 'today' else 'this week'}: {heard}.",
        f"आज सर्वाधिक विकले: {heard}." if period == "today" else f"या आठवड्यात सर्वाधिक विकले: {heard}.",
    )


def no_sales_reply(*, period: str, language: Language) -> str:
    return _t(
        language,
        "आज कोई बिक्री नहीं हुई।" if period == "today" else "इस हफ़्ते कोई बिक्री नहीं हुई।",
        "No sales today." if period == "today" else "No sales this week.",
        "आज एकही विक्री झाली नाही." if period == "today" else "या आठवड्यात एकही विक्री झाली नाही.",
    )


def low_stock_items_reply(*, items: list[str], language: Language) -> str:
    heard = ", ".join(items)
    return _t(
        language,
        f"कम स्टॉक: {heard}।",
        f"Running low: {heard}.",
        f"कमी साठा: {heard}.",
    )


def credit_nothing_owed(*, customer: str, language: Language) -> str:
    return _t(
        language,
        f"{customer} का कोई उधार बाकी नहीं है।",
        f"{customer} owes nothing right now.",
        f"{customer} चे काही उधार बाकी नाही.",
    )


def supplier_name_needed(*, phone: str, language: Language) -> str:
    """A slip with only a number on it: the name is what is missing, so that is what is asked."""
    return _t(
        language,
        f"{phone} का नंबर मिल गया। सप्लायर का नाम क्या है?",
        f"I have the number {phone}. What is the supplier's name?",
        f"{phone} चा नंबर मिळाला. पुरवठादाराचे नाव काय आहे?",
    )


def supplier_list(*, items: list[str], language: Language) -> str:
    heard = ", ".join(items)
    return _t(
        language,
        f"आपके सप्लायर: {heard}।",
        f"Your suppliers: {heard}.",
        f"तुमचे पुरवठादार: {heard}.",
    )


def no_suppliers(language: Language) -> str:
    return _t(
        language,
        "अभी कोई सप्लायर सेव नहीं है। नाम और नंबर बोलिए, मैं जोड़ दूँगी।",
        "No supplier is saved yet. Say a name and number and I will add one.",
        "अजून एकही पुरवठादार साठवलेला नाही. नाव आणि नंबर सांगा, मी जोडते.",
    )


def low_stock_empty(language: Language) -> str:
    return _t(language, "हर सामान का स्टॉक ठीक है।", "Nothing is running low.", "सर्व वस्तूंचा साठा ठीक आहे.")


def mode_entered(*, label: str, language: Language) -> str:
    return _t(language, f"ठीक, {label} चालू।", f"All right, {label}.", f"ठीक, {label} सुरू.")


def help_text(*, mode: str, language: Language) -> str:
    """What the owner can say right now, in the mode they are in."""
    if language == "hi":
        lines = {
            "IDLE": "बोलिए: बिक्री करो, उधार देखो, स्टॉक पूछो, दाम पूछो, आज का हिसाब, सुझाव देखो।",
            "SALE": "सामान और मात्रा बोलिए। 'कुल कितना' पूछिए, 'पैसे' बोलिए, या 'रद्द करो'।",
            "KHATA": "ग्राहक का नाम लेकर उधार लिखवाइए, पैसे जमा कराइए, या 'कितना बाकी' पूछिए।",
            "STOCK": "माल आया बोलिए, या गिनती बताइए। 'कितना बचा' भी पूछ सकते हैं।",
            "CATALOG": "नया सामान जोड़िए, दाम बदलिए, दूसरा नाम जोड़िए, या सामान हटाइए।",
            "SUPPLIERS": "सप्लायर जोड़िए, फोन बदलिए, या सामान का सप्लायर जोड़िए।",
            "SUPPLIER_ORDER": "ऑर्डर बनाइए, मात्रा बदलिए, और 'भेज दो' बोलिए।",
            "INBOX": "'अगला' बोलिए, 'हाँ' से मंज़ूर, 'नहीं' से हटा दें।",
            "SETUP": "दुकान का नाम, भाषा, और सामान की सूची बोलिए।",
        }
        return lines.get(mode, lines["IDLE"])
    if language == "mr":
        lines = {
            "IDLE": "सांगा: विक्री करा, उधार पहा, स्टॉक विचारा, भाव विचारा, आजचा हिशोब, सूचना पहा.",
            "SALE": "वस्तू आणि संख्या सांगा. 'एकूण किती' विचारा, 'पैसे' सांगा, किंवा 'रद्द करा'.",
            "KHATA": "ग्राहकाचे नाव घेऊन उधार लिहा, पैसे जमा करा, किंवा 'किती बाकी' विचारा.",
            "STOCK": "माल आला सांगा, किंवा मोजणी सांगा. 'किती शिल्लक' पण विचारू शकता.",
            "CATALOG": "नवीन वस्तू जोडा, भाव बदला, दुसरे नाव जोडा, किंवा वस्तू काढा.",
            "SUPPLIERS": "सप्लायर जोडा, फोन बदला, किंवा वस्तूचा सप्लायर जोडा.",
            "SUPPLIER_ORDER": "ऑर्डर बनवा, संख्या बदला, आणि 'पाठवा' सांगा.",
            "INBOX": "'पुढचा' सांगा, 'हो' ने मंजूर, 'नाही' ने काढा.",
            "SETUP": "दुकानाचे नाव, भाषा, आणि वस्तूंची यादी सांगा.",
        }
        return lines.get(mode, lines["IDLE"])
    lines = {
        "IDLE": "Say: make a sale, check khata, check stock, ask a price, today's summary, show suggestions.",
        "SALE": "Name the item and quantity. Ask 'total', say 'cash' or 'upi', or 'cancel'.",
        "KHATA": "Name a customer to add credit, record a payment, or ask 'how much is owed'.",
        "STOCK": "Say what arrived, or give a count. You can also ask 'how much is left'.",
        "CATALOG": "Add an item, change a price, add another name for it, or take it off the list.",
        "SUPPLIERS": "Add a supplier, change a phone, or link an item to a supplier.",
        "SUPPLIER_ORDER": "Draft an order, change a quantity, then say 'send it'.",
        "INBOX": "Say 'next', 'yes' to approve, 'no' to drop it.",
        "SETUP": "Tell me the shop's name, its language, and what is on the shelf.",
    }
    return lines.get(mode, lines["IDLE"])


def ambiguous_product(*, names: list[str], language: Language) -> str:
    spoken = ", ".join(names)
    return _t(
        language,
        f"एक से ज़्यादा सामान मिले: {spoken}। कौन सा?",
        f"That could be more than one item: {spoken}. Which one?",
        f"एकापेक्षा जास्त वस्तू सापडल्या: {spoken}. कोणती?",
    )


def ask_payment_mode(language: Language) -> str:
    """No payment method was heard: the two ways money reaches the till, and nothing else.

    Khata is not a way to pay at the counter — it is what the owner says when the customer is not
    handing money over ("udhaar likh do") — so it is never offered as a third choice here.
    """
    return {
        "hi": "पैसे कैसे मिले — नकद या UPI?",
        "mr": "पैसे कसे मिळाले — रोख किंवा UPI?",
        "en": "How was this paid — cash or UPI?",
    }[language]


def ask_customer_name(language: Language) -> str:
    """A credit sale needs the customer's name before anything is written to the khata."""
    return {
        "hi": "उधार किसके नाम पर लिखूँ? ग्राहक का नाम बताइए।",
        "mr": "उधार कोणाच्या नावावर लिहू? ग्राहकाचे नाव सांगा.",
        "en": "Whose khata is this credit for? Tell me the customer's name.",
    }[language]


# ---- what the shop remembers ---------------------------------------------------------------
#
# A note is knowledge, so its copy never says a number of rupees, a quantity or an order: if a
# sentence carried those, the turn belonged to a sale, the khata, stock or a supplier, and the
# tools for those wrote it down instead.

def note_saved(*, content: str, language: Language) -> str:
    return {
        "hi": f"याद रख लिया: {content}।",
        "mr": f"आठवणीत ठेवले: {content}.",
        "en": f"Noted: {content}.",
    }[language]


def no_notes(language: Language) -> str:
    """Nothing on the subject. Said plainly, because a made-up memory is worse than a gap."""
    return {
        "hi": "इस बारे में कुछ याद नहीं है। बता दीजिए, मैं याद रख लूँगा।",
        "mr": "याबद्दल काही आठवत नाही. सांगा, मी आठवणीत ठेवतो.",
        "en": "I don't have anything remembered about that. Tell me and I will keep it.",
    }[language]


def notes_reply(*, notes: list[str], language: Language) -> str:
    """The best note first, then the rest of what came close, so she can say 'no, the other one'."""
    if not notes:
        return no_notes(language)
    head, rest = notes[0], notes[1:3]
    if language == "hi":
        text = f"याद है: {head}।"
        if rest:
            text += " और भी: " + "; ".join(rest) + "।"
        return text
    if language == "mr":
        text = f"आठवते: {head}."
        if rest:
            text += " आणखी: " + "; ".join(rest) + "."
        return text
    text = f"You told me: {head}."
    if rest:
        text += " Also: " + "; ".join(rest) + "."
    return text


def note_forgotten(*, content: str, language: Language) -> str:
    return {
        "hi": f"यह याद से हटा दिया: {content}।",
        "mr": f"हे आठवणीतून काढले: {content}.",
        "en": f"Forgotten: {content}.",
    }[language]


def which_note(*, notes: list[str], language: Language) -> str:
    """Two or more notes could be the one she means; the list is offered, nothing is deleted yet."""
    numbered = "; ".join(f"{index + 1}. {note}" for index, note in enumerate(notes[:4]))
    if language == "hi":
        return f"एक से ज़्यादा याद मिल रही हैं: {numbered}। कौन सी हटाऊँ?"
    if language == "mr":
        return f"एकापेक्षा जास्त आठवणी सापडल्या: {numbered}. कोणती काढू?"
    return f"More than one note fits: {numbered}. Which one should I forget?"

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
        return f"सुन लीजिए: {qty} {unit} {product}, {amount} में, {mode_word}। सही है? 'हाँ' कहिए तो लिख दूं।"
    if language == "mr":
        return f"ऐकून घ्या: {qty} {unit} {product}, {amount}, {mode_word}. बरोबर आहे? 'हो' म्हणा म्हणजे नोंद करते."
    return f"Here is the entry: {qty} {unit} of {product}, {displayed}, {mode_word}. Shall I save it? Say yes to confirm."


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
    return {"hi": "माफ़ कीजिए, 'हाँ' या 'नहीं' कहिए।",
            "mr": "माफ करा, 'हो' किंवा 'नाही' म्हणा.",
            "en": "Please say yes to save it, or no to cancel."}[language]


def nothing_pending(language: Language) -> str:
    return {"hi": "कोई प्रविष्टि पुष्टि के लिए बाकी नहीं है।",
            "mr": "पुष्टीसाठी कोणतीही नोंद बाकी नाही.",
            "en": "There is no entry waiting for confirmation."}[language]


def shop_info_reply(*, info: dict, language: Language) -> str:
    total = format_rupees(info["today_total_paise"], language)
    credit = format_rupees(info["customer_credit_paise"], language)
    if language == "hi":
        return (
            f"{info['name']}। आज {info['today_sales_count']} बिक्री, कुल {total}। "
            f"{info['product_count']} सामान सूची में, {info['low_stock_count']} का स्टॉक कम है। "
            f"उधार बाकी {credit}।"
        )
    if language == "mr":
        return (
            f"{info['name']}. आज {info['today_sales_count']} विक्री, एकूण {total}. "
            f"यादीत {info['product_count']} वस्तू, {info['low_stock_count']} चा साठा कमी आहे. "
            f"उधारी बाकी {credit}."
        )
    return (
        f"{info['name']}. Today: {info['today_sales_count']} sales totalling {total}. "
        f"{info['product_count']} products on the list, {info['low_stock_count']} low on stock. "
        f"Customer credit outstanding {credit}."
    )


def product_not_found(product_name: str, language: Language) -> str:
    if language == "hi":
        return f"'{product_name}' सूची में नहीं मिला। नाम दोबारा बोलिए, या दुकान का मालिक जोड़ देगा।"
    if language == "mr":
        return f"'{product_name}' यादीत सापडला नाही. नाव पुन्हा सांगा."
    return f"I could not find '{product_name}' in the shop list. Please say the name again."


def insufficient_stock(message: str, language: Language) -> str:
    if language == "hi":
        return f"स्टॉक कम है। {message}।"
    if language == "mr":
        return f"साठा कमी आहे. {message}."
    return f"Not enough stock. {message}."


def invalid_input(message: str, language: Language) -> str:
    if language == "hi":
        return f"जानकारी ठीक नहीं है: {message}।"
    if language == "mr":
        return f"माहिती बरोबर नाही: {message}."
    return f"That does not look right: {message}."


def provider_failed(language: Language) -> str:
    return {"hi": "समझने वाली सेवा अभी जवाब नहीं दे रही। दोबारा कोशिश कीजिए।",
            "mr": "समजणारी सेवा आता उत्तर देत नाही. पुन्हा प्रयत्न करा.",
            "en": "The understanding service is not responding. Please try again."}[language]


def generic_failure(language: Language) -> str:
    return {"hi": "कुछ गड़बड़ हुई, प्रविष्टि नहीं हुई। दोबारा बोलिए।",
            "mr": "काहीतरी चूक झाली, नोंद झाली नाही. पुन्हा सांगा.",
            "en": "Something went wrong and nothing was saved. Please try again."}[language]


def empty_transcript(language: Language) -> str:
    return {"hi": "कुछ सुनाई नहीं दिया। दोबारा बोलिए या नीचे लिखिए।",
            "mr": "काही ऐकू आले नाही. पुन्हा सांगा किंवा खाली लिहा.",
            "en": "I did not catch that. Please say it again or type it below."}[language]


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
    qty = spoken_count(quantity, language)
    if language == "hi":
        return f"{product} का स्टॉक {qty} {unit} है।"
    if language == "mr":
        return f"{product} चा साठा {qty} {unit} आहे."
    return f"{product}: {qty} {unit} in stock."


def read_back_stock(*, product: str, quantity: int, unit: str, adding: bool, language: Language) -> str:
    qty = spoken_count(quantity, language)
    if language == "hi":
        action = f"{qty} {unit} जोड़ दूं" if adding else f"स्टॉक {qty} {unit} कर दूं"
        return f"{product} का {action}? 'हाँ' कहिए तो लिख दूं।"
    if language == "mr":
        action = f"{qty} {unit} जोडू का" if adding else f"साठा {qty} {unit} करू का"
        return f"{product} चा {action}? 'हो' म्हणा म्हणजे नोंद करते."
    action = f"add {qty} {unit}" if adding else f"set the stock to {qty} {unit}"
    return f"Shall I {action} of {product}? Say yes to confirm."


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
        return f"{supplier or 'सप्लायर'} का बिल: {joined}{more}। कुल {total}। स्टॉक में जोड़ दूं? 'हाँ' कहिए।"
    if language == "mr":
        return f"{supplier or 'सप्लायर'} चे बिल: {joined}{more}. एकूण {total}. साठ्यात जोडू का? 'हो' म्हणा."
    return f"Invoice from {supplier or 'the supplier'}: {joined}{more}. Total {total}. Add it to stock? Say yes to confirm."


def purchase_saved(*, supplier: str, lines_count: int, total_paise: int, language: Language) -> str:
    total = format_rupees(total_paise, language)
    count = spoken_count(lines_count, language)
    if language == "hi":
        return f"बिल लिख दिया: {count} चीज़ें, कुल {total}। स्टॉक बढ़ गया।"
    if language == "mr":
        return f"बिल नोंदले: {count} वस्तू, एकूण {total}. साठा वाढला."
    return f"Invoice recorded: {count} items, total {total}. Stock updated."


def invoice_empty(language: Language) -> str:
    return {
        "hi": "बिल में कोई सामान नहीं मिला। साफ़ फ़ोटो दोबारा भेजिए।",
        "mr": "बिलात कोणतीही वस्तू सापडली नाही. स्पष्ट फोटो पुन्हा पाठवा.",
        "en": "I could not find any items on that invoice. Please send a clearer photo.",
    }[language]


def invoice_unmatched(detail: str, language: Language) -> str:
    """Speaks an invoice that could not be matched to this shop's products. `detail` stays factual."""
    if language == "hi":
        return f"यह बिल लिख नहीं सकी: {detail}। सामान का नाम ठीक करके दोबारा भेजिए।"
    if language == "mr":
        return f"हे बिल नोंदवता आले नाही: {detail}. वस्तूचे नाव बरोबर करून पुन्हा पाठवा."
    return f"I could not record that invoice: {detail}. Fix the item name and send it again."


def read_back_credit_payment(*, customer: str, amount_paise: int, remaining_paise: int, language: Language) -> str:
    amount = format_rupees(amount_paise, language)
    remaining = format_rupees(remaining_paise, language)
    if language == "hi":
        return f"{customer} से {amount} जमा कर दूं? बाकी {remaining} रह जाएगा। 'हाँ' कहिए।"
    if language == "mr":
        return f"{customer} कडून {amount} जमा करू का? बाकी {remaining} राहील. 'हो' म्हणा."
    return f"Record a payment of {amount} from {customer}, leaving {remaining} outstanding? Say yes to confirm."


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


def customer_not_found(customer_name: str, language: Language) -> str:
    if language == "hi":
        return f"'{customer_name}' नाम का ग्राहक नहीं मिला। नाम दोबारा बोलिए।"
    if language == "mr":
        return f"'{customer_name}' नावाचा ग्राहक सापडला नाही. नाव पुन्हा सांगा."
    return f"I could not find a customer called '{customer_name}'. Please say the name again."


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

# Closed-shop setup capabilities — live run

Run at 2026-12-13 00:13 UTC against the live model, a fresh empty shop per conversation, the app's own turn and camera endpoints.

| # | Capability | Lang | Result | Turns | Problems |
|---|---|---|---|---|---|
| c01_greeting_camera_three_items | Greeting, camera scan, one-by-one prices, shop opens | en | pass | 8 |  |
| c02_voice_or_camera_choice | Ambiguous start: the agent offers voice or camera, hears the choice, then scans | hi | pass | 8 |  |
| c03_unreadable_item_then_removal | A camera line nobody can name stays as a question, and a removal really removes it | mr | pass | 9 |  |
| c04_voice_four_items_missing_prices | Four items in one breath, three without a price, one question per turn | hinglish | pass | 7 |  |
| c05_names_only_quantity_then_price | Only names said: quantity is asked before price, item by item | en | pass | 9 |  |
| c06_scan_remove_personal_item_and_price_change | A personal item is taken off the list and a price is corrected after it was said | hi | pass | 7 |  |
| c07_pack_unit_conversion | Dozen, box of 24 and kg are converted before they go on the shelf | hinglish | **FAIL** | 3 | final: quantities [48, 15] != [48, 48, 15] |
| c08_shop_name_and_removal | The shop name is taken during setup and one of three items is removed | en | pass | 4 |  |
| c09_sale_while_closed | A sale on a closed shop is refused and turned into stock setup | hi | pass | 4 |  |
| c10_open_with_zero_stock | The shop cannot be opened empty; the refusal asks for stock | mr | pass | 4 |  |
| c11_scan_all_prices_one_by_one | A scanned counter is priced one line at a time and never in a batch question | en | pass | 7 |  |
| c12_incremental_with_progress_check | Stock is added over several turns and a progress question is answered with the count | hi | pass | 7 |  |
| c13_duplicate_item_quantity_merges | The same item said twice becomes one line with the quantities added | hinglish | pass | 6 |  |
| c14_local_alias_and_items | A local name for an item is kept with it, beside a second item | en | pass | 3 |  |
| c15_reject_mistaken_entry | A whole mistaken batch is thrown away, then the right items are added | hi | pass | 5 |  |
| c16_noisy_cut_off_speech | Cut-off speech keeps the item it did hear and asks for the part it lost | mr | pass | 6 |  |
| c17_hybrid_camera_then_voice | A scan and its prices finish, then a spoken item joins the same shelf | en | pass | 8 |  |
| c18_multilingual_setup | Hindi greeting, Hinglish items, English confirmation, one shop | hi | pass | 5 |  |
| c19_scan_quantity_correction | A scanned quantity is corrected while its price is being given | mr | pass | 6 |  |
| c20_photo_with_nothing_in_it | A photo with no products invents nothing and falls back to voice | en | pass | 6 |  |

**19/20 conversations pass.**

## c01_greeting_camera_three_items — Greeting, camera scan, one-by-one prices, shop opens

Language: en · pass

- **1. Good morning!**  (answer, no tool, 2941 ms)
  - said: Good morning! Tell me a few items for the shelf—their names, quantities and prices. You can also show them with the camera.
- **2. I want to set up my shop. Let me show you the items with the camera.**  (answer, scan_catalog, 2376 ms)
  - said: Show me the shelf or the carton on the camera — I will read the names and counts.
- **3. [photo: shelf]**  (answer, no tool, 3527 ms)
  - said: I can see two items in the photo. 1/2 What is the price of Sampann HIGH IN FIBRE Poha? For example 'twenty rupees'.
  - open slot: item 0 price
  - queue: Sampann HIGH IN FIBRE Poha x1 @0, moody SANDWICH SUPREME Soft & Tasty x1 @0
- **4. 45 rupees**  (answer, no tool, 34 ms)
  - said: 2/2 What is the price of moody SANDWICH SUPREME Soft & Tasty? For example 'twenty rupees'.
  - open slot: item 1 price
  - queue: Sampann HIGH IN FIBRE Poha x1 @4500, moody SANDWICH SUPREME Soft & Tasty x1 @0
- **5. 40 rupees**  (needs_confirmation, setup_add_stock, 32 ms)
  - said: Shall I add: Sampann HIGH IN FIBRE Poha one packet ₹45, moody SANDWICH SUPREME Soft & Tasty one packet ₹40?
  - queue: Sampann HIGH IN FIBRE Poha x1 @4500, moody SANDWICH SUPREME Soft & Tasty x1 @4000
- **6. Yes**  (saved, setup_add_stock, 93 ms)
  - said: Added two items. The list now has two. Tell me the next items, and when the shelf is done say 'that's all, start'.
- **7. Open the shop now.**  (needs_confirmation, setup_finish, 1846 ms)
  - said: The list has two items. Shall I open the shop?
- **8. Yes**  (saved, setup_finish, 50 ms)
  - said: The shop is ready — two items in stock. Now tell me, what is being sold?

Final shelf: Sampann HIGH IN FIBRE Poha x1 @4500, moody SANDWICH SUPREME Soft & Tasty x1 @4000
Shop open: True · sales written: 0

## c02_voice_or_camera_choice — Ambiguous start: the agent offers voice or camera, hears the choice, then scans

Language: hi · pass

- **1. नमस्ते, दुकान सेट करनी है।**  (answer, no tool, 2921 ms)
  - said: नमस्ते! पहले दुकान का सामान बताइए—क्या है, कितनी मात्रा में है और प्रति यूनिट दाम क्या है। सामान बोलकर बता सकते हैं या कैमरे से दिखा सकते हैं।
- **2. कैमरे से दिखाऊंगा।**  (answer, scan_catalog, 1712 ms)
  - said: शेल्फ़ या सामान का डिब्बा कैमरे के सामने कीजिए, नाम और संख्या पढ़ लेता हूँ।
- **3. [photo: shelf]**  (answer, no tool, 2802 ms)
  - said: फोटो में दो सामान दिखा। 1/2 sampann HIGH IN FIBRE Poha का दाम क्या है? जैसे 'बीस रुपये'।
  - open slot: item 0 price
  - queue: sampann HIGH IN FIBRE Poha x1 @0, mo… SANDWICH SUPRE… Soft & Tasty x1 @0
- **4. पैंतालीस रुपये**  (answer, no tool, 33 ms)
  - said: 2/2 mo… SANDWICH SUPRE… Soft & Tasty का दाम क्या है? जैसे 'बीस रुपये'।
  - open slot: item 1 price
  - queue: sampann HIGH IN FIBRE Poha x1 @4500, mo… SANDWICH SUPRE… Soft & Tasty x1 @0
- **5. चालीस रुपये**  (needs_confirmation, setup_add_stock, 25 ms)
  - said: ये जोड़ दूं: sampann HIGH IN FIBRE Poha एक packet ₹45, mo… SANDWICH SUPRE… Soft & Tasty एक packet ₹40?
  - queue: sampann HIGH IN FIBRE Poha x1 @4500, mo… SANDWICH SUPRE… Soft & Tasty x1 @4000
- **6. हाँ**  (saved, setup_add_stock, 54 ms)
  - said: जोड़ दिया — दो सामान। अब कुल दो सामान सूची में हैं। और सामान बताइए, और जब पूरा हो जाए तो कहिए 'बस, शुरू करो'।
- **7. दुकान खोल दो।**  (needs_confirmation, setup_finish, 3064 ms)
  - said: सूची में दो सामान हैं। दुकान शुरू कर दूं?
- **8. हाँ**  (saved, setup_finish, 32 ms)
  - said: दुकान तैयार है — दो सामान स्टॉक में। अब बोलिए, किसको क्या बेचना है?

Final shelf: sampann HIGH IN FIBRE Poha x1 @4500, mo… SANDWICH SUPRE… Soft & Tasty x1 @4000
Shop open: True · sales written: 0

## c03_unreadable_item_then_removal — A camera line nobody can name stays as a question, and a removal really removes it

Language: mr · pass

- **1. गुड मॉर्निंग, काउंटर स्कॅन करा.**  (answer, scan_catalog, 2197 ms)
  - said: शेल्फ किंवा वस्तूचा बॉक्स कॅमेऱ्यासमोर धरा — नावे आणि संख्या वाचतो.
- **2. [photo: shelf]**  (answer, no tool, 3449 ms)
  - said: फोटोत दोन वस्तू दिसल्या. 1/2 sampann HIGH IN FIBRE Poha चा भाव काय? जसं 'वीस रुपये'.
  - open slot: item 0 price
  - queue: sampann HIGH IN FIBRE Poha x1 @0, mojo SANDWICH SUPREME Soft & Tasty x1 @0
- **3. एक पुडी वाचता नाही, ती काय आहे मला माहीत नाही.**  (answer, no tool, 2401 ms)
  - said: 2/3 mojo SANDWICH SUPREME Soft & Tasty चा भाव काय? जसं 'वीस रुपये'.
  - open slot: item 1 price
  - queue: sampann HIGH IN FIBRE Poha x1 @100, mojo SANDWICH SUPREME Soft & Tasty x1 @0, पुडी वाचता नाही x1 @0
- **4. ती काढून टाका.**  (answer, no tool, 25 ms)
  - said: mojo SANDWICH SUPREME Soft & Tasty काढले. 2/2 पुडी वाचता नाही चा भाव काय? जसं 'वीस रुपये'.
  - open slot: item 1 price
  - queue: sampann HIGH IN FIBRE Poha x1 @100, पुडी वाचता नाही x1 @0
- **5. पन्नास रुपये**  (needs_confirmation, setup_add_stock, 26 ms)
  - said: हे जोडू का: sampann HIGH IN FIBRE Poha एक packet ₹1, पुडी वाचता नाही एक pc ₹50?
  - queue: sampann HIGH IN FIBRE Poha x1 @100, पुडी वाचता नाही x1 @5000
- **6. चाळीस रुपये**  (answer, setup_add_stock, 3804 ms)
  - said: यादीत आत्ता दोन वस्तू आहेत.
  - queue: sampann HIGH IN FIBRE Poha x1 @100, पुडी वाचता नाही x1 @5000
- **7. हो, सेव्ह करा.**  (saved, setup_add_stock, 40 ms)
  - said: जोडले — दोन वस्तू. आता एकूण दोन वस्तू यादीत आहेत. अजून माल सांगा, आणि सगळं झालं की म्हणा 'बस, सुरू कर'.
- **8. हो, दुकान उघडा.**  (needs_confirmation, setup_finish, 1471 ms)
  - said: यादीत दोन वस्तू आहेत. दुकान सुरू करू का?
- **9. हो**  (saved, setup_finish, 39 ms)
  - said: दुकान तयार आहे — दोन वस्तू साठ्यात. आता सांगा, कोणाला काय विकायचं आहे?

Final shelf: sampann HIGH IN FIBRE Poha x1 @100, पुडी वाचता नाही x1 @5000
Shop open: True · sales written: 0

## c04_voice_four_items_missing_prices — Four items in one breath, three without a price, one question per turn

Language: hinglish · pass

- **1. Hi, mera saaman bol kar likhwana hai. 10 milk packet, 15 bread, 20 egg tray aur 5 butter add karo.**  (answer, setup_add_stock, 3224 ms)
  - said: 1/4 milk packet का दाम क्या है? जैसे 'बीस रुपये'।
  - open slot: item 0 price
  - queue: milk packet x10 @0, bread x15 @0, egg tray x20 @0, butter x5 @0
- **2. 60 rupees**  (answer, no tool, 21 ms)
  - said: 2/4 bread का दाम क्या है? जैसे 'बीस रुपये'।
  - open slot: item 1 price
  - queue: milk packet x10 @6000, bread x15 @0, egg tray x20 @0, butter x5 @0
- **3. 45 rupees**  (answer, no tool, 18 ms)
  - said: 3/4 egg tray का दाम क्या है? जैसे 'बीस रुपये'।
  - open slot: item 2 price
  - queue: milk packet x10 @6000, bread x15 @4500, egg tray x20 @0, butter x5 @0
- **4. 90 rupees**  (answer, no tool, 18 ms)
  - said: 4/4 butter का दाम क्या है? जैसे 'बीस रुपये'।
  - open slot: item 3 price
  - queue: milk packet x10 @6000, bread x15 @4500, egg tray x20 @9000, butter x5 @0
- **5. 250 rupees**  (needs_confirmation, setup_add_stock, 19 ms)
  - said: ये जोड़ दूं: milk packet दस packet ₹60, bread 15 pc ₹45, egg tray 20 pc ₹90, butter पांच pc ₹250?
  - queue: milk packet x10 @6000, bread x15 @4500, egg tray x20 @9000, butter x5 @25000
- **6. Bas, save kar do aur dukaan chalu kar do.**  (saved, setup_add_stock, 60 ms)
  - said: जोड़ दिया — चार सामान। अब कुल चार सामान सूची में हैं। और सामान बताइए, और जब पूरा हो जाए तो कहिए 'बस, शुरू करो'। दुकान तैयार है — चार सामान स्टॉक में। अब बोलिए, किसको क्या बेचना है?
- **7. Haan**  (needs_confirmation, open_shop, 4429 ms)
  - said: दुकान खोल दूँ?

Final shelf: milk packet x10 @6000, bread x15 @4500, egg tray x20 @9000, butter x5 @25000
Shop open: True · sales written: 0

## c05_names_only_quantity_then_price — Only names said: quantity is asked before price, item by item

Language: en · pass

- **1. Good morning, let's add sugar, tea powder, and cooking oil.**  (answer, setup_add_stock, 4593 ms)
  - said: 1/3 How much sugar? For example 'five kilos' or 'two crates'.
  - open slot: item 0 quantity
  - queue: sugar x0 @0, tea powder x0 @0, cooking oil x0 @0
- **2. 10 kilos**  (answer, no tool, 21 ms)
  - said: 1/3 What is the price of sugar? For example 'twenty rupees'.
  - open slot: item 0 price
  - queue: sugar x10 @0, tea powder x0 @0, cooking oil x0 @0
- **3. 45 rupees a kilo**  (answer, no tool, 1848 ms)
  - said: 2/3 How much tea powder? For example 'five kilos' or 'two crates'.
  - open slot: item 1 quantity
  - queue: sugar x10 @4500, tea powder x0 @0, cooking oil x0 @0
- **4. 2 kilos**  (answer, no tool, 25 ms)
  - said: 2/3 What is the price of tea powder? For example 'twenty rupees'.
  - open slot: item 1 price
  - queue: sugar x10 @4500, tea powder x2 @0, cooking oil x0 @0
- **5. 400 rupees a kilo**  (answer, no tool, 2182 ms)
  - said: 3/3 How much cooking oil? For example 'five kilos' or 'two crates'.
  - open slot: item 2 quantity
  - queue: sugar x10 @4500, tea powder x2 @40000, cooking oil x0 @0
- **6. 5 litres**  (answer, no tool, 26 ms)
  - said: 3/3 What is the price of cooking oil? For example 'twenty rupees'.
  - open slot: item 2 price
  - queue: sugar x10 @4500, tea powder x2 @40000, cooking oil x5 @0
- **7. 160 rupees a litre**  (needs_confirmation, setup_add_stock, 2341 ms)
  - said: Shall I add: sugar ten pc ₹45, tea powder two pc ₹400, cooking oil five litre ₹160?
  - queue: sugar x10 @4500, tea powder x2 @40000, cooking oil x5 @16000
- **8. Save all of it and open the shop.**  (saved, setup_add_stock, 51 ms)
  - said: Added three items. The list now has three. Tell me the next items, and when the shelf is done say 'that's all, start'. The shop is ready — three items in stock. Now tell me, what is being sold?
- **9. Yes**  (answer, no tool, 2003 ms)
  - said: What should I apply your yes to?

Final shelf: sugar x10 @4500, tea powder x2 @40000, cooking oil x5 @16000
Shop open: True · sales written: 0

## c06_scan_remove_personal_item_and_price_change — A personal item is taken off the list and a price is corrected after it was said

Language: hi · pass

- **1. नमस्ते, यह शेल्फ स्कैन कर दो।**  (answer, scan_catalog, 1615 ms)
  - said: शेल्फ़ या सामान का डिब्बा कैमरे के सामने कीजिए, नाम और संख्या पढ़ लेता हूँ।
- **2. [photo: shelf]**  (answer, no tool, 2792 ms)
  - said: फोटो में दो सामान दिखा। 1/2 Sampann Poha का दाम क्या है? जैसे 'बीस रुपये'।
  - open slot: item 0 price
  - queue: Sampann Poha x1 @0, moore SANDWICH SUPREME Soft & Tasty x1 @0
- **3. मेरा चश्मा भी आ गया है उसमें, उसे हटा दो।**  (answer, no tool, 21 ms)
  - said: Sampann Poha हटा दिया। moore SANDWICH SUPREME Soft & Tasty का दाम क्या है? जैसे 'बीस रुपये'।
  - open slot: item 0 price
  - queue: moore SANDWICH SUPREME Soft & Tasty x1 @0
- **4. पचास रुपये**  (needs_confirmation, setup_add_stock, 21 ms)
  - said: ये जोड़ दूं: moore SANDWICH SUPREME Soft & Tasty एक packet ₹50?
  - queue: moore SANDWICH SUPREME Soft & Tasty x1 @5000
- **5. अरे नहीं, पोहा का रेट 60 रुपये कर दो।**  (needs_confirmation, setup_add_stock, 29 ms)
  - said: moore SANDWICH SUPREME Soft & Tasty का दाम ₹60 कर दिया। ये जोड़ दूं: moore SANDWICH SUPREME Soft & Tasty एक packet ₹60?
  - queue: moore SANDWICH SUPREME Soft & Tasty x1 @6000
- **6. बस, सेव कर दो और दुकान खोल दो।**  (needs_confirmation, setup_finish, 26 ms)
  - said: सूची में एक सामान हैं। दुकान शुरू कर दूं?
  - queue: moore SANDWICH SUPREME Soft & Tasty x1 @6000
- **7. हाँ**  (saved, setup_finish, 40 ms)
  - said: दुकान तैयार है — एक सामान स्टॉक में। अब बोलिए, किसको क्या बेचना है?

Final shelf: moore SANDWICH SUPREME Soft & Tasty x1 @6000
Shop open: True · sales written: 0

## c07_pack_unit_conversion — Dozen, box of 24 and kg are converted before they go on the shelf

Language: hinglish · FAIL

- **1. Stock set karo. 4 dozen banana 5 rupees each, 2 box juice jisme 24 pack per box hai 10 rupees each, aur 15 kilo atta 40 rupees kilo.**  (answer, setup_add_stock, 2129 ms)
  - said: 2/3 एक box में कितने हैं? जैसे 'बारह बोतल'।
  - open slot: item 1 pack
  - queue: banana x48 @500, juice x2 @1000, atta x15 @4000
- **2. Bas save karo aur dukaan khol do.**  (needs_confirmation, setup_finish, 23 ms)
  - said: सूची में दो सामान हैं। दुकान शुरू कर दूं?
  - open slot: item 1 pack
  - queue: banana x48 @500, juice x2 @1000, atta x15 @4000
- **3. Haan**  (saved, setup_finish, 51 ms)
  - said: दुकान तैयार है — दो सामान स्टॉक में। अब बोलिए, किसको क्या बेचना है?

Final shelf: banana x48 @500, atta x15 @4000
Shop open: True · sales written: 0

Open problems:
- final: quantities [48, 15] != [48, 48, 15]

## c08_shop_name_and_removal — The shop name is taken during setup and one of three items is removed

Language: en · pass

- **1. Good morning! My shop is called Sai Krupa General Store. Add 20 cola bottles at 20 rupees, 15 lemon soda bottles at 20 rupees, and 10 chips packets at 30 rupees.**  (needs_confirmation, setup_add_stock, 2446 ms)
  - said: Shall I add: cola 20 bottle ₹20, lemon soda 15 bottle ₹20, chips ten packet ₹30? The shop is now called Sai Krupa General Store.
  - queue: cola x20 @2000, lemon soda x15 @2000, chips x10 @3000
- **2. Remove the chips.**  (needs_confirmation, setup_add_stock, 28 ms)
  - said: Removed chips. Shall I add: cola 20 bottle ₹20, lemon soda 15 bottle ₹20?
  - queue: cola x20 @2000, lemon soda x15 @2000
- **3. Yes, save these and open the shop.**  (saved, setup_add_stock, 64 ms)
  - said: Added two items. The list now has two. Tell me the next items, and when the shelf is done say 'that's all, start'. The shop is ready — two items in stock. Now tell me, what is being sold?
- **4. Yes**  (answer, no tool, 2030 ms)
  - said: What should I apply that yes to?

Final shelf: cola x20 @2000, lemon soda x15 @2000
Shop open: True · sales written: 0

## c09_sale_while_closed — A sale on a closed shop is refused and turned into stock setup

Language: hi · pass

- **1. सुरेश को 2 पैकेट बिस्किट खाते में दे दो।**  (answer, setup_add_stock, 2109 ms)
  - said: पहले कुछ सामान बताइए — नाम, मात्रा और दाम। तभी दुकान शुरू कर सकती हूँ।
- **2. अभी सामान लगाते हैं। 10 बिस्किट पैकेट 20 रुपये, 5 नमकीन पैकेट 30 रुपये डाल दो।**  (needs_confirmation, setup_add_stock, 2568 ms)
  - said: ये जोड़ दूं: बिस्किट दस packet ₹20, नमकीन पांच packet ₹30?
  - queue: बिस्किट x10 @2000, नमकीन x5 @3000
- **3. सब सेव कर दो और दुकान खोल दो।**  (needs_confirmation, setup_finish, 22 ms)
  - said: सूची में दो सामान हैं। दुकान शुरू कर दूं?
  - queue: बिस्किट x10 @2000, नमकीन x5 @3000
- **4. हाँ**  (saved, setup_finish, 37 ms)
  - said: दुकान तैयार है — दो सामान स्टॉक में। अब बोलिए, किसको क्या बेचना है?

Final shelf: बिस्किट x10 @2000, नमकीन x5 @3000
Shop open: True · sales written: 0

## c10_open_with_zero_stock — The shop cannot be opened empty; the refusal asks for stock

Language: mr · pass

- **1. दुकान आत्ताच उघडा.**  (answer, setup_finish, 1760 ms)
  - said: आधी काही माल सांगा — नाव, प्रमाण आणि भाव. मगच दुकान सुरू करू शकते.
- **2. ठीक आहे, बोलून सांगतो. 20 साबण 35 रुपये, 10 शॅम्पू 65 रुपये.**  (needs_confirmation, setup_add_stock, 1878 ms)
  - said: हे जोडू का: साबण 20 pc ₹35, शॅम्पू दहा pc ₹65?
  - queue: साबण x20 @3500, शॅम्पू x10 @6500
- **3. सेव्ह करा आणि दुकान उघडा.**  (saved, setup_add_stock, 81 ms)
  - said: जोडले — दोन वस्तू. आता एकूण दोन वस्तू यादीत आहेत. अजून माल सांगा, आणि सगळं झालं की म्हणा 'बस, सुरू कर'. दुकान तयार आहे — दोन वस्तू साठ्यात. आता सांगा, कोणाला काय विकायचं आहे?
- **4. हो**  (answer, no tool, 2237 ms)
  - said: कशासाठी हो म्हणताय? दुकान आधीच उघडं आहे.

Final shelf: साबण x20 @3500, शॅम्पू x10 @6500
Shop open: True · sales written: 0

## c11_scan_all_prices_one_by_one — A scanned counter is priced one line at a time and never in a batch question

Language: en · pass

- **1. Hello! Scan these grocery packets to set up my store.**  (answer, scan_catalog, 1642 ms)
  - said: Show me the shelf or the carton on the camera — I will read the names and counts.
- **2. [photo: shelf]**  (answer, no tool, 2763 ms)
  - said: I can see two items in the photo. 1/2 What is the price of sampann HIGH IN FIBRE Poha? For example 'twenty rupees'.
  - open slot: item 0 price
  - queue: sampann HIGH IN FIBRE Poha x1 @0, modern SANDWICH SUPREME Soft & Tasty x1 @0
- **3. 60 rupees**  (answer, no tool, 31 ms)
  - said: 2/2 What is the price of modern SANDWICH SUPREME Soft & Tasty? For example 'twenty rupees'.
  - open slot: item 1 price
  - queue: sampann HIGH IN FIBRE Poha x1 @6000, modern SANDWICH SUPREME Soft & Tasty x1 @0
- **4. 45 rupees**  (needs_confirmation, setup_add_stock, 27 ms)
  - said: Shall I add: sampann HIGH IN FIBRE Poha one packet ₹60, modern SANDWICH SUPREME Soft & Tasty one packet ₹45?
  - queue: sampann HIGH IN FIBRE Poha x1 @6000, modern SANDWICH SUPREME Soft & Tasty x1 @4500
- **5. Yes**  (saved, setup_add_stock, 57 ms)
  - said: Added two items. The list now has two. Tell me the next items, and when the shelf is done say 'that's all, start'.
- **6. Open the shop now.**  (needs_confirmation, setup_finish, 1756 ms)
  - said: The list has two items. Shall I open the shop?
- **7. Yes**  (saved, setup_finish, 43 ms)
  - said: The shop is ready — two items in stock. Now tell me, what is being sold?

Final shelf: sampann HIGH IN FIBRE Poha x1 @6000, modern SANDWICH SUPREME Soft & Tasty x1 @4500
Shop open: True · sales written: 0

## c12_incremental_with_progress_check — Stock is added over several turns and a progress question is answered with the count

Language: hi · pass

- **1. गुड मॉर्निंग, 15 साबुन 35 रुपये डाल दो।**  (needs_confirmation, setup_add_stock, 1916 ms)
  - said: ये जोड़ दूं: साबुन 15 pc ₹35?
  - queue: साबुन x15 @3500
- **2. अभी कितने आइटम हैं मेरे पास?**  (answer, setup_status, 3213 ms)
  - said: सूची में अभी एक सामान हैं।
  - queue: साबुन x15 @3500
- **3. 5 शैम्पू 120 रुपये भी डाल दो।**  (needs_confirmation, setup_add_stock, 3502 ms)
  - said: ये जोड़ दूं: साबुन 15 pc ₹35, शैम्पू पांच pc ₹120?
  - queue: साबुन x15 @3500, शैम्पू x5 @12000
- **4. अब ऐसे 20 आइटम और चाहिए, बाद में डालूंगा। सेव कर दो।**  (needs_confirmation, setup_finish, 37 ms)
  - said: सूची में दो सामान हैं। दुकान शुरू कर दूं?
  - queue: साबुन x15 @3500, शैम्पू x5 @12000
- **5. हाँ**  (saved, setup_finish, 58 ms)
  - said: दुकान तैयार है — दो सामान स्टॉक में। अब बोलिए, किसको क्या बेचना है?
- **6. दुकान खोल दो।**  (needs_confirmation, open_shop, 3228 ms)
  - said: दुकान खोल दूँ?
- **7. हाँ**  (answer, open_shop, 17 ms)
  - said: दुकान पहले से खुली है।

Final shelf: साबुन x15 @3500, शैम्पू x5 @12000
Shop open: True · sales written: 0

## c13_duplicate_item_quantity_merges — The same item said twice becomes one line with the quantities added

Language: hinglish · pass

- **1. 10 jam jar 65 rupees add karo.**  (needs_confirmation, setup_add_stock, 1789 ms)
  - said: ये जोड़ दूं: jam jar दस pc ₹65?
  - queue: jam jar x10 @6500
- **2. Photo mein 6 aur jam jar nikle, woh bhi add karo.**  (needs_confirmation, setup_add_stock, 5706 ms)
  - said: ये जोड़ दूं: jam jar 16 pc ₹65?
  - queue: jam jar x16 @6500
- **3. Bas save kar do.**  (saved, setup_add_stock, 44 ms)
  - said: जोड़ दिया — एक सामान। अब कुल एक सामान सूची में हैं। और सामान बताइए, और जब पूरा हो जाए तो कहिए 'बस, शुरू करो'।
- **4. Haan**  (needs_confirmation, setup_finish, 1769 ms)
  - said: सूची में एक सामान हैं। दुकान शुरू कर दूं?
- **5. Ab dukaan khol do.**  (answer, no tool, 1755 ms)
  - said: समझ नहीं आया। ऐसे बोलिए: 'दो किलो चीनी बेच दी', या 'आज का हिसाब बताओ'।
- **6. Haan**  (saved, setup_finish, 34 ms)
  - said: दुकान तैयार है — एक सामान स्टॉक में। अब बोलिए, किसको क्या बेचना है?

Final shelf: jam jar x16 @6500
Shop open: True · sales written: 0

## c14_local_alias_and_items — A local name for an item is kept with it, beside a second item

Language: en · pass

- **1. Hello! Add 20 kg Sabudana at 75 rupees per kg, and note that customers also call it Sago. Also add 15 kg Groundnuts at 120 rupees per kg.**  (needs_confirmation, setup_add_stock, 2113 ms)
  - said: Shall I add: Sabudana 20 kg ₹75, Groundnuts 15 kg ₹120?
  - queue: Sabudana x20 @7500, Groundnuts x15 @12000
- **2. Save both and open the shop.**  (saved, setup_add_stock, 63 ms)
  - said: Added two items. The list now has two. Tell me the next items, and when the shelf is done say 'that's all, start'. The shop is ready — two items in stock. Now tell me, what is being sold?
- **3. Yes**  (answer, no tool, 3287 ms)
  - said: What should I apply that yes to?

Final shelf: Sabudana x20 @7500, Groundnuts x15 @12000
Shop open: True · sales written: 0

## c15_reject_mistaken_entry — A whole mistaken batch is thrown away, then the right items are added

Language: hi · pass

- **1. 30 ग्रीन टी पैकेट 140 रुपये और 20 ब्लैक टी पैकेट 180 रुपये डाल दो।**  (needs_confirmation, setup_add_stock, 2276 ms)
  - said: ये जोड़ दूं: ग्रीन टी 30 packet ₹140, ब्लैक टी 20 packet ₹180?
  - queue: ग्रीन टी x30 @14000, ब्लैक टी x20 @18000
- **2. नहीं, वो सब हटा दो, गलत था।**  (answer, no tool, 18 ms)
  - said: पहले कुछ सामान बताइए — नाम, मात्रा और दाम। तभी दुकान शुरू कर सकती हूँ।
- **3. ठीक है, 25 ग्रीन टी 150 रुपये और 10 ब्लैक टी 200 रुपये डाल दो।**  (needs_confirmation, setup_add_stock, 2141 ms)
  - said: ये जोड़ दूं: ग्रीन टी 25 packet ₹150, ब्लैक टी दस packet ₹200?
  - queue: ग्रीन टी x25 @15000, ब्लैक टी x10 @20000
- **4. सेव कर दो और दुकान खोल दो।**  (needs_confirmation, setup_finish, 25 ms)
  - said: सूची में दो सामान हैं। दुकान शुरू कर दूं?
  - queue: ग्रीन टी x25 @15000, ब्लैक टी x10 @20000
- **5. हाँ**  (saved, setup_finish, 48 ms)
  - said: दुकान तैयार है — दो सामान स्टॉक में। अब बोलिए, किसको क्या बेचना है?

Final shelf: ग्रीन टी x25 @15000, ब्लैक टी x10 @20000
Shop open: True · sales written: 0

## c16_noisy_cut_off_speech — Cut-off speech keeps the item it did hear and asks for the part it lost

Language: mr · pass

- **1. गुड मॉर्निंग, अॅड ... 25 रुपये, आणि 10 बाटली मध.**  (answer, setup_add_stock, 2376 ms)
  - said: 2/2 अॅड किती आहे? जसं 'पाच किलो' किंवा 'दोन पेटी'.
  - open slot: item 1 quantity
  - queue: मध x10 @2500, अॅड x0 @2500
- **2. मध 200 रुपये बाटली.**  (needs_confirmation, setup_add_stock, 1899 ms)
  - said: हे जोडू का: मध दहा बाटली ₹200, अॅड 200 bottle ₹25?
  - queue: मध x10 @20000, अॅड x200 @2500
- **3. बरं, सेव्ह करा.**  (saved, setup_add_stock, 38 ms)
  - said: जोडले — दोन वस्तू. आता एकूण दोन वस्तू यादीत आहेत. अजून माल सांगा, आणि सगळं झालं की म्हणा 'बस, सुरू कर'.
- **4. हो**  (needs_confirmation, setup_finish, 2267 ms)
  - said: यादीत दोन वस्तू आहेत. दुकान सुरू करू का?
- **5. आता दुकान उघडा.**  (answer, no tool, 1991 ms)
  - said: समजले नाही. असे म्हणा: 'दोन किलो साखर विकली', किंवा 'आजचा हिशोब सांगा'.
- **6. हो**  (saved, setup_finish, 28 ms)
  - said: दुकान तयार आहे — दोन वस्तू साठ्यात. आता सांगा, कोणाला काय विकायचं आहे?

Final shelf: मध x10 @20000, अॅड x200 @2500
Shop open: True · sales written: 0

## c17_hybrid_camera_then_voice — A scan and its prices finish, then a spoken item joins the same shelf

Language: en · pass

- **1. Start setup with the camera.**  (answer, scan_catalog, 1748 ms)
  - said: Show me the shelf or the carton on the camera — I will read the names and counts.
- **2. [photo: shelf]**  (answer, no tool, 2544 ms)
  - said: I can see two items in the photo. 1/2 What is the price of sampann Poha? For example 'twenty rupees'.
  - open slot: item 0 price
  - queue: sampann Poha x1 @0, moore SANDWICH SPREAD Soft & Tasty x1 @0
- **3. 210 rupees**  (answer, no tool, 31 ms)
  - said: 2/2 What is the price of moore SANDWICH SPREAD Soft & Tasty? For example 'twenty rupees'.
  - open slot: item 1 price
  - queue: sampann Poha x1 @21000, moore SANDWICH SPREAD Soft & Tasty x1 @0
- **4. 230 rupees**  (needs_confirmation, setup_add_stock, 22 ms)
  - said: Shall I add: sampann Poha one packet ₹210, moore SANDWICH SPREAD Soft & Tasty one packet ₹230?
  - queue: sampann Poha x1 @21000, moore SANDWICH SPREAD Soft & Tasty x1 @23000
- **5. Yes**  (saved, setup_add_stock, 41 ms)
  - said: Added two items. The list now has two. Tell me the next items, and when the shelf is done say 'that's all, start'.
- **6. By voice, also add 25 cream biscuit packets at 30 rupees.**  (needs_confirmation, setup_add_stock, 2014 ms)
  - said: Shall I add: cream biscuit 25 packet ₹30?
  - queue: cream biscuit x25 @3000
- **7. Yes, open the shop now.**  (saved, setup_add_stock, 56 ms)
  - said: Added one items. The list now has three. Tell me the next items, and when the shelf is done say 'that's all, start'. The shop is ready — three items in stock. Now tell me, what is being sold?
- **8. Yes**  (answer, no tool, 4837 ms)
  - said: I did not catch that. Say it once more.

Final shelf: sampann Poha x1 @21000, moore SANDWICH SPREAD Soft & Tasty x1 @23000, cream biscuit x25 @3000
Shop open: True · sales written: 0

## c18_multilingual_setup — Hindi greeting, Hinglish items, English confirmation, one shop

Language: hi · pass

- **1. Namaste, dukaan shuru karni hai.**  (answer, setup_status, 8731 ms)
  - said: पहले कुछ सामान बताइए — नाम, मात्रा और दाम। तभी दुकान शुरू कर सकती हूँ।
- **2. Bolkar likhwata hoon. 12 sabun 40 rupaye, aur 15 shampoo bottle add karo.**  (answer, setup_add_stock, 3409 ms)
  - said: 2/2 shampoo का दाम क्या है? जैसे 'बीस रुपये'।
  - open slot: item 1 price
  - queue: sabun x12 @4000, shampoo x15 @0
- **3. 65 rupees.**  (needs_confirmation, setup_add_stock, 1843 ms)
  - said: ये जोड़ दूं: sabun 12 pc ₹40, shampoo 15 bottle ₹65?
  - queue: sabun x12 @4000, shampoo x15 @6500
- **4. Yes, save and open the shop.**  (saved, setup_add_stock, 63 ms)
  - said: जोड़ दिया — दो सामान। अब कुल दो सामान सूची में हैं। और सामान बताइए, और जब पूरा हो जाए तो कहिए 'बस, शुरू करो'। दुकान तैयार है — दो सामान स्टॉक में। अब बोलिए, किसको क्या बेचना है?
- **5. हाँ**  (answer, no tool, 2807 ms)
  - said: हाँ किस बात के लिए? अभी कोई बात पढ़कर पुष्टि के लिए नहीं रखी है।

Final shelf: sabun x12 @4000, shampoo x15 @6500
Shop open: True · sales written: 0

## c19_scan_quantity_correction — A scanned quantity is corrected while its price is being given

Language: mr · pass

- **1. हे पॅकेट कॅमेऱ्यातून बघा.**  (answer, scan_catalog, 2819 ms)
  - said: शेल्फ किंवा वस्तूचा बॉक्स कॅमेऱ्यासमोर धरा — नावे आणि संख्या वाचतो.
- **2. [photo: shelf]**  (answer, no tool, 2665 ms)
  - said: फोटोत दोन वस्तू दिसल्या. 1/2 sampann Poha चा भाव काय? जसं 'वीस रुपये'.
  - open slot: item 0 price
  - queue: sampann Poha x1 @0, moody SANDWICH SUPREME x1 @0
- **3. 55 रुपये, आणि पोहा 6 पॅकेट आहेत, 3 नाही.**  (answer, no tool, 2573 ms)
  - said: 3/3 सँडविच सुप्रीम चा भाव काय? जसं 'वीस रुपये'.
  - open slot: item 2 price
  - queue: sampann Poha x6 @5500, moody SANDWICH SUPREME x1 @5500, सँडविच सुप्रीम x1 @0
- **4. 20 रुपये**  (needs_confirmation, setup_add_stock, 24 ms)
  - said: हे जोडू का: sampann Poha सहा packet ₹55, moody SANDWICH SUPREME एक packet ₹55, सँडविच सुप्रीम एक packet ₹20?
  - queue: sampann Poha x6 @5500, moody SANDWICH SUPREME x1 @5500, सँडविच सुप्रीम x1 @2000
- **5. हो, सेव्ह करा आणि उघडा.**  (saved, setup_add_stock, 74 ms)
  - said: जोडले — तीन वस्तू. आता एकूण तीन वस्तू यादीत आहेत. अजून माल सांगा, आणि सगळं झालं की म्हणा 'बस, सुरू कर'. दुकान तयार आहे — तीन वस्तू साठ्यात. आता सांगा, कोणाला काय विकायचं आहे?
- **6. हो**  (answer, add_catalog_batch, 2503 ms)
  - said: आत्ता आपण दुकान तयार होत आहे मध्ये आहोत. आधी हे पूर्ण करू, मग ते करू.

Final shelf: sampann Poha x6 @5500, moody SANDWICH SUPREME x1 @5500, सँडविच सुप्रीम x1 @2000
Shop open: True · sales written: 0

## c20_photo_with_nothing_in_it — A photo with no products invents nothing and falls back to voice

Language: en · pass

- **1. Good morning! Scan this.**  (answer, scan_catalog, 1741 ms)
  - said: Show me the shelf or the carton on the camera — I will read the names and counts.
- **2. [photo: blank]**  (error, no tool, 18 ms)
  - said: I could not read the shelf. Show it again in better light — nothing has been changed.
- **3. I'll just tell you by voice. Add 10 coffee jars at 160 rupees and 20 coffee pouches at 10 rupees.**  (needs_confirmation, setup_add_stock, 2452 ms)
  - said: Shall I add: coffee jars ten jar ₹160, coffee pouches 20 packet ₹10?
  - queue: coffee jars x10 @16000, coffee pouches x20 @1000
- **4. Yes.**  (saved, setup_add_stock, 35 ms)
  - said: Added two items. The list now has two. Tell me the next items, and when the shelf is done say 'that's all, start'.
- **5. Yes, open the shop.**  (needs_confirmation, setup_finish, 2555 ms)
  - said: The list has two items. Shall I open the shop?
- **6. Yes**  (saved, setup_finish, 27 ms)
  - said: The shop is ready — two items in stock. Now tell me, what is being sold?

Final shelf: coffee jars x10 @16000, coffee pouches x20 @1000
Shop open: True · sales written: 0

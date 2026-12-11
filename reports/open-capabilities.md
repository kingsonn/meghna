# Open-shop conversations

**37/50 pass** against the live model. Each is one conversation on a shop of its own,
graded on the tools that ran, the rows written and what was said, never on exact wording.

| # | Conversation | Result | Time |
| --- | --- | --- | --- |
| 1 | Unattributed multi-item batch sale, explicit cash | pass | 5.1s |

- **> Record a sale of 3 kg potatoes and 2 kg tomatoes, cash.**
  - < 2 items added. Bill so far 170 rupees. Anything else? Here is the entry: three kg Potatoes ₹90, two kg Tomatoes ₹80. Total ₹170, cash. Shall I save it? Say yes.
- **> Yes.**
  - < Saved. 2 items, ₹170 in all.

| 2 | Sale without cash or UPI: the mode is asked, never assumed | pass | 8.8s |

- **> Record a sale of 2 packets of milk and 1 bread loaf.**
  - < 2 items added. Bill so far 109 rupees. Anything else? How was this paid — cash or UPI?
- **> UPI.**
  - < Here is the entry: two packet Milk 500ml ₹68, one piece Bread ₹41. Total ₹109, UPI. Shall I save it? Say yes.
- **> Haan.**
  - < Saved. 2 items, ₹109 in all.

| 3 | Payment lock: an unrelated question waits behind cash or UPI | pass | 22.8s |

- **> Bill 1 kg sugar and 2 packets of biscuits.**
  - < 2 items added. Bill so far 64 rupees. Anything else? How was this paid — cash or UPI?
- **> Wait, how much khata does Suresh have?**
  - < Suresh owes ₹850. How was this paid — cash or UPI?
- **> Cash.**
  - < one kg Sugar ₹44, two packet Parle-G Biscuits ₹20. Total 64 rupees. How is it being paid?
- **> Yes.**
  - < Saved. 2 items, ₹64 in all.

| 4 | Payment lock: an explicit cancel discards the draft | pass | 5.5s |

- **> 3 kg rice.**
  - < Added three Rice. Bill so far 156 rupees. Anything else? How was this paid — cash or UPI?
- **> Cancel the transaction.**
  - < Fine, that entry was not saved.

| 5 | Compound turn: an unattributed sale plus a named khata entry | FAIL: khata Ramesh: 0 != 50000 | 22.9s |

- **> Add sales of 2 kg potatoes and 1 kg tomatoes, and add 500 in Ramesh's khata.**
  - < Put 500 rupees on Ramesh's khata? That makes 500 rupees owed. 2 items added. Bill so far 100 rupees. Anything else?
- **> Cash.**
  - < Here is the entry: two kg Potatoes ₹60, one kg Tomatoes ₹40. Total ₹100, cash. Shall I save it? Say yes.
- **> Yes.**
  - < Saved. 2 items, ₹100 in all.
- **> Haan.**
  - < Okay, noted.

| 6 | An open order is attributed to a customer on khata mid-draft | pass | 9.8s |

- **> 2 packets of milk and 1 bread loaf.**
  - < 2 items added. Bill so far 109 rupees. Anything else? How was this paid — cash or UPI?
- **> Add Ramesh as the customer to this order and put it on his khata.**
  - < Here is the entry: two packet Milk 500ml ₹68, one piece Bread ₹41. Total ₹109, credit. On Ramesh's khata. Shall I save it? Say yes.
- **> Yes.**
  - < Saved. 2 items, ₹109 in all.

| 7 | Customer order and full khata attribution in one breath | pass | 4.1s |

- **> Customer Ramesh ke order ka likho: 2 kg tomato aur 3 kg onion, aur uske khate mein poora order likh do.**
  - < 2 सामान जोड़ दिए। अब बिल 170 रुपये का है। और कुछ? Ramesh के खाते में। सुन लीजिए: दो किलो Tomatoes ₹80, तीन किलो Onions ₹90. कुल 170 रुपये, उधार. Ramesh के खाते में। सही है? 'हाँ' कहिए।
- **> Yes.**
  - < लिख दिया गया। दो चीज़ें, कुल ₹170।

| 8 | Khata first, sale second: a receipt is not mixed into the sale | FAIL: khata Ramesh: 0 != 50000 | 17.3s |

- **> Ramesh ke khate mein 500 likho aur ek sale likho 50 tamatar ka.**
  - < रमेश के खाते में ₹500 जोड़ना है। टमाटर की बिक्री में आपका मतलब 50 किलो है या ₹50 के टमाटर?
- **> Haan, khate mein likh do.**
  - < Ramesh के खाते में 500 रुपये उधार लिखूँ? अब कुल 500 रुपये बाकी होगा।

| 9 | Clearing a whole khata in cash | pass | 2.9s |

- **> Ramesh ka khata clear kar do, usne poora cash de diya.**
  - < Ramesh से ₹779 जमा कर दूं? बाकी ₹0 रह जाएगा। 'हाँ' कहिए।
- **> Haan.**
  - < जमा लिख दिया। Ramesh का अब ₹0 बाकी है।

| 10 | Partial khata repayment by UPI | pass | 3.2s |

- **> Suresh ne 300 rupaye UPI se khate ke jama kiye hain.**
  - < Suresh से ₹300 जमा कर दूं? बाकी ₹550 रह जाएगा। 'हाँ' कहिए।
- **> Yes.**
  - < जमा लिख दिया। Suresh का अब ₹550 बाकी है।

| 11 | An unlisted item is refused, and no payment mode is asked for it | pass | 7.0s |

- **> Sell 2 packets of Saffron to a customer.**
  - < I could not find 'that item' in the shop list. Please say the name again.

| 12 | Mixed basket: the missing item is flagged, the rest is billed | pass | 10.9s |

- **> Bill 2 kg sugar and 1 bottle of olive oil.**
  - < 1 items added. Bill so far 88 rupees. Anything else? Olive oil is not in the catalogue, so it is not on the bill. How was this paid — cash or UPI?
- **> Cash.**
  - < Here is the entry: two kg Sugar ₹88. Total ₹88, cash. Shall I save it? Say yes.
- **> Yes.**
  - < Saved. 1 items, ₹88 in all.

| 13 | The shelf does not change while the shop is open | pass | 3.7s |

- **> Add 20 packets of biscuits at 14 rupees to my stock.**
  - < The shelf does not change while the shop is open. Close the shop first and I will change it.

| 14 | Quantity edited mid-draft, then the payment gate still applies | pass | 11.8s |

- **> 5 packets of chips and 2 cola bottles.**
  - < 2 items added. Bill so far 140 rupees. Anything else? How was this paid — cash or UPI?
- **> Make it 3 chips instead of 5.**
  - < Done, three Chips. The bill is 100 rupees now. How was this paid — cash or UPI?
- **> UPI.**
  - < Here is the entry: three packet Chips ₹60, two bottle Cola ₹40. Total ₹100, UPI. Shall I save it? Say yes.
- **> Yes.**
  - < Saved. 2 items, ₹100 in all.

| 15 | Selling more than the shelf holds is refused | pass | 3.3s |

- **> Sell 50 kg sugar, cash.**
  - < Not enough stock. Only 15 kg of Sugar is left, so I cannot take 50 kg.

| 16 | A new khata customer created during the sale | pass | 6.6s |

- **> Give 1 kg dal and 1 litre oil to new customer Meena on khata.**
  - < 2 items added. Bill so far 300 rupees. Anything else? On Meena's khata. Here is the entry: one kg Toor Dal ₹145, one litre Sunflower Oil ₹155. Total ₹300, credit. On Meena's khata. Shall I save it? Say yes.
- **> Yes.**
  - < Saved. 2 items, ₹300 in all.

| 17 | Loose weight, half a kilo and a quarter, no mode given | FAIL: 0 sale(s) written, 1 expected | 14.5s |

- **> Half kg sugar and 250 grams tea powder.**
  - < The bill only takes whole-kilo quantities for sugar and tea powder. Should I enter 1 kg of each, or leave them off for now?
- **> Cash.**
  - < Got it, cash. I can enter only whole kilos here—should I make it 1 kg sugar and 1 kg tea powder, or leave those items off?
- **> Yes.**
  - < 2 items added. Bill so far 284 rupees. Anything else? How was this paid — cash or UPI?

| 18 | Payment mode switched mid-draft before the yes | pass | 2.9s |

- **> 2 packets of butter, cash.**
  - < Added two Butter. Bill so far 112 rupees. Anything else? Here is the entry: two packet Butter ₹112. Total ₹112, cash. Shall I save it? Say yes.
- **> Customer is paying by UPI instead.**
  - < Here is the entry: two packet Butter ₹112. Total ₹112, UPI. Shall I save it? Say yes.
- **> Yes.**
  - < Saved. 1 items, ₹112 in all.

| 19 | Low stock list is capped at five | pass | 2.6s |

- **> What items are we running low on in the inventory?**
  - < Running low: Milk 500ml 2 packet, Bread 3 pc, Sugar 3 kg, Eggs 4 pc, Salt 4 kg.

| 20 | Total khata and the five largest debtors | pass | 4.3s |

- **> How much total khata is left in the table, and who all have khata left?**
  - < Total credit outstanding ₹4,850. Largest: Mahesh ₹1,200; Suresh ₹850; Anita ₹700.

| 21 | One item's stock, read only | pass | 2.7s |

- **> How much inventory of sugar is left?**
  - < Sugar: 13 kg in stock.

| 22 | How much of one item was sold today | pass | 2.6s |

- **> How much tomato was sold today?**
  - < Today: 8 kg of Tomatoes, 320 rupees.

| 23 | Back-to-back lookups: stock, sold today, top debtor, collections | pass | 10.6s |

- **> How much milk is left?**
  - < Milk 500ml: 6 packet in stock.
- **> How many milk packets were sold today?**
  - < Today: 14 packet of Milk 500ml, 476 rupees.
- **> Who has the highest khata due?**
  - < Total credit outstanding ₹2,050. Largest: Mahesh ₹1,200; Suresh ₹850.
- **> How much cash and UPI have we collected today?**
  - < Meghna Kirana Store. Today: 2 sales totalling ₹636 — ₹476 cash, ₹160 UPI, ₹0 on credit. 18 products on the list, 1 low on stock. Customer credit outstanding ₹2,050.

| 24 | A lookup followed straight by a sale | pass | 14.0s |

- **> What items are running low?**
  - < Running low: Milk 500ml 2 packet, Bread 3 pc, Sugar 3 kg, Namkeen Mix 4 packet, Salt 4 kg.
- **> Okay, bill 1 kg potatoes and 1 kg onions.**
  - < 2 items added. Bill so far 60 rupees. Anything else? How was this paid — cash or UPI?
- **> Cash.**
  - < Here is the entry: one kg Potatoes ₹30, one kg Onions ₹30. Total ₹60, cash. Shall I save it? Say yes.
- **> Yes.**
  - < Saved. 2 items, ₹60 in all.

| 25 | A customer whose khata is empty | pass | 2.6s |

- **> How much khata is left for Kavita?**
  - < Kavita has nothing outstanding.

| 26 | Today's best sellers are capped at five | pass | 2.7s |

- **> Which items sold the most today?**
  - < Best sellers today: Milk 500ml 14 packet, Potatoes 11 kg, Tomatoes 8 kg, Bread 7 pc, Sugar 6 kg.

| 27 | Listing saved suppliers | pass | 2.7s |

- **> Which suppliers do I have saved?**
  - < Your suppliers: Green Valley Agro 9876543210, Patel Wholesale 9123456789.

| 28 | Ordering with no supplier saved: the card scan adds one first | FAIL: 0 order(s) written, 1 expected | 18.4s |

- **> Order 20 kg tomatoes from a supplier.**
  - < The order reads: Tomatoes 20. The rate comes with the bill. Send it?
- **> [card-green-valley]**
  - < GREEN VALLEY AGRO, 9876543210 — add this supplier?
- **> Yes.**
  - < Added GREEN VALLEY AGRO to your suppliers.
- **> Yes.**
  - < I did not catch that. Say it once more. How was this paid — cash or UPI?

| 29 | A supplier added by voice alone | pass | 6.1s |

- **> Add a new supplier named Verma Distributors, number 9820112345.**
  - < Added Verma Distributors to your suppliers.
- **> Yes.**
  - < What should I apply that yes to?

| 30 | A card with no number: the number is asked, digit by digit | FAIL: supplier 'Sharma Traders' not saved ([]); turn 2 said 'That number seems incomplete. Please tell me the full 10-digit mobile number.': none of ['5 digits', 'remaining', 'पांच'] | 17.5s |

- **> Add a supplier from this slip.**
  - < Tell me Sharma Traders's 10-digit mobile number; that is the number kept for orders.
- **> 98201**
  - < That number seems incomplete. Please tell me the full 10-digit mobile number.
- **> 12345.**
  - < That number is still incomplete. Please tell me the full 10-digit mobile number.
- **> Yes.**
  - < Please send the full 10-digit mobile number for Sharma Traders.

| 31 | A slip with only a number: the name is asked before saving | FAIL: turn 1 said 'Patel, 9123456789 — add this supplier?': none of ['name'] | 5.9s |

- **> Scan this supplier number.**
  - < Patel, 9123456789 — add this supplier?
- **> Patel Wholesale.**
  - < Patel Wholesale, 9123456789 — add this supplier?
- **> Yes.**
  - < Added Patel Wholesale to your suppliers.

| 32 | Ordering items the shop does not stock yet | pass | 4.7s |

- **> Send an order to Patel Wholesale for 15 boxes of mangoes and 10 packs of saffron.**
  - < Order to Patel Wholesale: mangoes 15, saffron ten. The rate comes with the bill. Send it?
- **> Yes.**
  - < Sent the order to Patel Wholesale by email.

| 33 | A quantity edited before the email goes out | pass | 12.1s |

- **> Order 10 bags of sugar and 20 packets of tea from Verma Distributors.**
  - < Order to Verma Distributors: Sugar ten, Tea Leaves 20. The rate comes with the bill. Send it?
- **> Make it 15 bags of sugar instead.**
  - < Sugar set to 15.
- **> Yes.**
  - < Sent the order to Verma Distributors by email.

| 34 | Ordering from a name that is not saved yet | pass | 13.3s |

- **> Order 50 kg onions from Gupta Mandi.**
  - < I could not find Gupta Mandi.
- **> 9811122233.**
  - < Order to Gupta Mandi: Onions 50. The rate comes with the bill. Send it?
- **> Yes.**
  - < Sent the order to Gupta Mandi by email.
- **> Yes.**
  - < What would you like me to confirm?

| 35 | Ramesh Distributors is not Ramesh the customer | FAIL: 0 order(s) written, 1 expected | 15.8s |

- **> Send an order to Ramesh Distributors for 10 packets of salt.**
  - < Order to Ramesh Distributors: Salt ten. The rate comes with the bill. Send it?
- **> Now add 200 to customer Ramesh's khata.**
  - < Put 200 rupees on Ramesh's khata? That makes 200 rupees owed.
- **> Yes.**
  - < Put 200 rupees on Ramesh's khata. They owe 200 rupees.
- **> Yes.**
  - < Put 200 rupees on Ramesh's khata? That makes 400 rupees owed.

| 36 | Onboarding holds the floor until the supplier is saved | pass | 2.6s |

- **> Wait, how much sugar is left in stock?**
  - < Sugar: 40 kg in stock. Tell me Sharma Traders's 10-digit mobile number; that is the number kept for orders.
- **> 98201**
  - < 9-8-2-0-1. Tell me the remaining 5 digits.
- **> 12345.**
  - < Sharma Traders, 9820112345 — add this supplier?
- **> Yes.**
  - < Added Sharma Traders to your suppliers.

| 37 | A sale and a supplier order in one breath | FAIL: 0 sale(s) written, 1 expected; 0 order(s) written, 1 expected; turn 1 said 'Order to Green Valley Agro: Onions 30. The rate comes with the bill. Send it?': none of ['cash', 'UPI'] | 26.1s |

- **> Record a sale of 2 kg onions, and also order 30 kg onions from Green Valley Agro.**
  - < Order to Green Valley Agro: Onions 30. The rate comes with the bill. Send it?
- **> Cash.**
  - < Here is the entry: 30 kg Onions ₹900. Total ₹900, cash. Shall I save it? Say yes.
- **> Yes.**
  - < Sorry, I could not read that. Say the item, the quantity and the price again.
- **> Yes.**
  - < Order to Green Valley Agro: Onions 30. The rate comes with the bill. Send it?

| 38 | A supplier order cancelled mid-draft sends no email | pass | 4.1s |

- **> Order 10 boxes of biscuits from Patel Wholesale.**
  - < Order to Patel Wholesale: Parle-G Biscuits ten. The rate comes with the bill. Send it?
- **> Cancel that order, don't send it.**
  - < Fine, that entry was not saved.

| 39 | One remembered place, one targeted answer | pass | 11.9s |

- **> Remember that I kept the Parle-G packets 3 steps right and 5 stacks up.**
  - < Noted: Parle-G packets are kept 3 steps to the right and 5 stacks up.
- **> Where did I keep the Parle-G packets?**
  - < You told me: Parle-G packets are kept 3 steps to the right and 5 stacks up. Also: the tea kettle is kept behind the counter.

| 40 | Two places for one thing, then the wrong one removed | FAIL: no active note carries 'left shelf' | 13.5s |

- **> Put the Parle-G packets on the left shelf now, remember that.**
  - < Noted: Parle-G packets are kept on the left shelf..
- **> Where are the Parle-G packets?**
  - < You told me: Parle-G packets are kept on the left shelf..
- **> They aren't 3 steps right anymore, remove that one.**
  - < Forgotten: Parle-G packets are kept on the left shelf..

| 41 | A date remembered, then asked for | pass | 7.2s |

- **> Remember that GST filing documents need to be submitted on the 18th of this month.**
  - < Noted: GST filing documents need to be submitted on the 18th of this month.
- **> What date did I say to submit the GST papers?**
  - < You told me: GST filing documents need to be submitted on the 18th of this month.

| 42 | Nothing was ever saved about it, and the shop says so | pass | 3.7s |

- **> Where did I keep the spare padlock keys?**
  - < I don't have anything remembered about that. Tell me and I will keep it.

| 43 | A promise is a note, not a rupee in the khata | pass | 7.9s |

- **> Remember that Ramesh promised to pay his khata on Friday.**
  - < Noted: Ramesh promised to pay his khata on Friday.
- **> When did Ramesh say he will pay?**
  - < You told me: Ramesh promised to pay his khata on Friday.

| 44 | Sale, khata, supplier order and a note in one breath | FAIL: 0 sale(s) written, 1 expected; 0 note(s), 1 expected; no active note carries 'blue crate'; turn 1 said "Put 400 rupees on Vikram's khata? That makes 400 rupees owed. Added two Suga | 39.8s |

- **> Bill 2 kg sugar, add 400 to Vikram's khata, order 25 kg sugar from Verma Distributors, and remember the blue crate is behind the counter.**
  - < Put 400 rupees on Vikram's khata? That makes 400 rupees owed. Added two Sugar. Bill so far 88 rupees. Anything else? Order to Verma Distributors: Sugar 25. The rate comes with the bill. Send it?
- **> UPI.**
  - < I did not catch that. Say it once more. Put 400 rupees on Vikram's khata? That makes 400 rupees owed.
- **> Yes.**
  - < Put 400 rupees on Vikram's khata. They owe 400 rupees. Order to Verma Distributors: Sugar 25. The rate comes with the bill. Send it?
- **> Yes.**
  - < Order to Verma Distributors: Sugar 25. The rate comes with the bill. Send it?
- **> Yes.**
  - < Sent the order to Verma Distributors by email.

| 45 | Rapid switching with no confirmation leaking into the next task | pass | 22.0s |

- **> How much khata does Deepak have?**
  - < Deepak owes ₹500.
- **> Remember Deepak's shop is next to the temple.**
  - < Noted: Deepak's shop is next to the temple.
- **> Clear Deepak's khata, he paid cash.**
  - < Record a payment of ₹500 from Deepak, leaving ₹0 outstanding? Say yes to confirm.
- **> Yes.**
  - < Payment recorded. Deepak now owes ₹0.
- **> Sell 1 kg sugar.**
  - < Added one Sugar. Bill so far 44 rupees. Anything else? How was this paid — cash or UPI?
- **> Cash.**
  - < Here is the entry: one kg Sugar ₹44. Total ₹44, cash. Shall I save it? Say yes.
- **> Yes.**
  - < Saved. 1 items, ₹44 in all.

| 46 | Chaos: a blocked shelf edit, an unlisted item, a memory and an order | pass | 18.7s |

- **> Add 50 packets of soap to inventory.**
  - < The shelf does not change while the shop is open. Close the shop first and I will change it.
- **> Okay leave it, sell 2 packets of saffron.**
  - < I could not find 'that item' in the shop list. Please say the name again.
- **> Where did I keep the blue crate?**
  - < You told me: the blue crate is behind the counter.
- **> Send an order to Patel Wholesale for 20 packets of soap.**
  - < Order to Patel Wholesale: Bath Soap 20. The rate comes with the bill. Send it?
- **> Yes.**
  - < Sent the order to Patel Wholesale by email.

| 47 | Morning rush: lookup, a blocked question, a sale, a khata order, a note | FAIL: 0 note(s), 1 expected | 32.3s |

- **> Good morning! What items are running low right now?**
  - < कम स्टॉक: Bread 3 pc, Sugar 3 kg, Salt 4 kg, Namkeen Mix 5 packet।
- **> Okay, bill 3 milk packets and 2 bread loaves.**
  - < 2 सामान जोड़ दिए। अब बिल 184 रुपये का है। और कुछ? पैसे कैसे मिले — नकद या UPI?
- **> Wait, how much sugar is left?**
  - < Sugar का स्टॉक 3 किलो है। पैसे कैसे मिले — नकद या UPI?
- **> UPI.**
  - < सुन लीजिए: तीन पैकेट Milk 500ml ₹102, दो नग Bread ₹82. कुल 184 रुपये, यूपीआई. सही है? 'हाँ' कहिए।
- **> Yes.**
  - < लिख दिया गया। दो चीज़ें, कुल ₹184।
- **> Now customer Anita ke order ka 5 kg rice aur 2 kg dal, poore order ko uske khate mein likh do.**
  - < 2 सामान जोड़ दिए। अब बिल 550 रुपये का है। और कुछ? Anita के खाते में। सुन लीजिए: पांच किलो Rice ₹260, दो किलो Toor Dal ₹290. कुल 550 रुपये, उधार. Anita के खाते में। सही है? 'हाँ' कहिए।
- **> Haan.**
  - < लिख दिया गया। दो चीज़ें, कुल ₹550।
- **> Remember that the milk crates arrived 2 packets short today.**
  - < दूध के कितने पैकेट आने थे और वास्तव में कितने आए?

| 48 | Supplier discovery by card, a quantity edit, then the order | FAIL: 0 order(s) written, 1 expected | 30.5s |

- **> Order 40 kg potatoes and 30 kg onions from a supplier.**
  - < The order reads: Potatoes 40, Onions 30. The rate comes with the bill. Send it?
- **> [card-kisan-mandi]**
  - < KISAN MANDI FRESH, 9876500011 — add this supplier?
- **> Yes.**
  - < Added KISAN MANDI FRESH to your suppliers.
- **> Make it 50 kg potatoes instead.**
  - < Not enough stock. Only 25 kg of Potatoes is left, so I cannot take 50 kg.
- **> Yes.**
  - < What would you like me to confirm? How was this paid — cash or UPI?
- **> Remember that Kisan Mandi truck arrives at 5 PM.**
  - < Noted: Kisan Mandi's truck arrives at 5 PM.
- **> What time does the Kisan Mandi truck arrive?**
  - < You told me: Kisan Mandi's truck arrives at 5 PM. How was this paid — cash or UPI?

| 49 | Busy afternoon: gate, khata, a full repayment, a cancelled sale, collections | pass | 42.5s |

- **> Add sales of 2 kg tomatoes and 1 kg onions, and add 350 in Suresh's khata.**
  - < क्या टमाटर-प्याज़ की बिक्री नकद/यूपीआई होगी या उधार? और 350 रुपये सuresh के पुराने उधार में अलग से जोड़ने हैं?
- **> Cash.**
  - < Suresh के खाते में 350 रुपये उधार लिखूँ? अब कुल 900 रुपये बाकी होगा। 2 सामान जोड़ दिए। अब बिल 110 रुपये का है। और कुछ?
- **> Yes.**
  - < Suresh के खाते में 350 रुपये लिख दिया। अब 900 रुपये बाकी है।
- **> Yes.**
  - < Suresh के खाते में 350 रुपये उधार लिखूँ? अब कुल 1250 रुपये बाकी होगा। लिख दिया गया। दो चीज़ें, कुल ₹110।
- **> Suresh just paid 900 UPI to clear his full khata.**
  - < Suresh से ₹900 जमा कर दूं? बाकी ₹0 रह जाएगा। 'हाँ' कहिए।
- **> Haan.**
  - < जमा लिख दिया। Suresh का अब ₹0 बाकी है।
- **> Sell 4 packets of Maggi.**
  - < Maggi Noodles चार जोड़ दिया। अब बिल 56 रुपये का है। और कुछ? पैसे कैसे मिले — नकद या UPI?
- **> Cancel the transaction.**
  - < ठीक है, यह प्रविष्टि नहीं लिखी गई।
- **> How much cash and UPI have we collected today?**
  - < Meghna Kirana Store। आज 2 बिक्री, कुल ₹110। इसमें ₹110 नकद, ₹0 यूपीआई, ₹0 उधार। 18 सामान सूची में, 1 का स्टॉक कम है। उधार बाकी ₹0।

| 50 | Evening: audit, memory cleanup, a closed-shop edit, then a sale after opening | FAIL: 0 sale(s) written, 1 expected; product 'biscuits' was never created ([]) | 41.9s |

- **> How much total khata is left across all customers, and who owes the most?**
  - < कुल उधार ₹4,850 बाकी है। सबसे ज़्यादा: Mahesh ₹1,200; Suresh ₹850; Anita ₹700।
- **> Remember that the green cash box key is in the top drawer.**
  - < याद रख लिया: हरी नकदी पेटी की चाबी ऊपर वाले दराज़ में है।।
- **> Actually, I moved the green cash box key to my pocket, remember that and remove the top drawer note.**
  - < यह याद से हटा दिया: हरी नकदी पेटी की चाबी ऊपर वाले दराज़ में है।।
- **> Where is the green cash box key?**
  - < याद है: हरी नकदी पेटी की चाबी मेरी जेब में है।।
- **> Add 25 boxes of biscuits at 30 rupees to inventory.**
  - < दुकान खुली है, तब सामान की सूची या भाव नहीं बदलते। पहले दुकान बंद कीजिए, फिर बदल दूँगी।
- **> Close the shop.**
  - < दुकान बंद कर दूँ? 'हाँ' कहिए।
- **> Now add 25 boxes of biscuits at 30 rupees.**
  - < दुकान खुली है, तब सामान की सूची या भाव नहीं बदलते। पहले दुकान बंद कीजिए, फिर बदल दूँगी। दुकान बंद कर दूँ? 'हाँ' कहिए।
- **> Yes, and open the shop again.**
  - < आज कोई बिक्री दर्ज नहीं हुई। दुकान बंद कर दी, खाता सुरक्षित है।
- **> Sell 1 box of biscuits, cash.**
  - < दुकान अभी बंद है। दुकान खोल दूँ? 'हाँ' कहिए, फिर बिक्री करेंगे।
- **> Yes.**
  - < दुकान खुल गई। बोलिए, क्या चाहिए?

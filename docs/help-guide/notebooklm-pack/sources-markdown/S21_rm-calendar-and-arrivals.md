HARI OM TUBEOS HELP GUIDE - Chapter 21: Purchase planner, RM inward calendar and expected arrivals
Section: Purchasing, stores and inward. Accurate as of 8 November 2026. Hari Om TubeOS is the ERP for a paper tube plant (sales orders, planning, shop floor, quality, purchasing, stores, reports).
Screenshots named in this file are in the visual handbook (Hari-Om-TubeOS-Help-Guide.html or .pdf), chapter 21.

# Purchase planner, RM inward calendar and expected arrivals

> **What it is:** the **Purchase planner** is the purchase desk's home: open POs with their balances on the left, a Week or Month calendar of booked deliveries in the centre, and what each paper grade needs over the next 30 days on the right. You book a delivery (a dated PO) from an open PO on it. The older **RM inward calendar** (propose an arrival, the Owner approves it into a draft PO) is kept at its own address, and **Expected arrivals** is the list of what vendors should deliver today and later.
> **Who uses it:** Planner, Store and Plant Manager book deliveries and propose arrivals; the Owner's own booking is approved at once and only the Owner approves proposed arrivals. The purchase desk records the dates vendors promise. GRN reads the pages and makes the GRN. GRN can also make a dated PO at the gate (Goods inward chapter).
> **Where:** Sidebar > Purchasing > Purchase planner (/purchase/scheduler), RM inward calendar (/purchase/scheduler/calendar), Open POs (/purchase/open-orders), Expected arrivals (/purchase/supplier-deliveries), Purchase reports > Vendor on-time (/purchase/reports/vendor-on-time)

## At a glance
- **Open PO first, dated PO second.** The Owner (or the desk, with the Owner's approval) raises an **open PO**: vendor, grades, rates, total kg. The planner then books **dated deliveries** from it. Each delivery becomes a normal, fully specified PO numbered after the open PO (OPO/17/03) that prints in the client's format. Gate bill, QC, GRN, partial inward and short close are unchanged.
- **Three panels on one page.** Left **Open POs** (total, called off, received, balance). Centre **Deliveries** (Week or Month). Right **Need · next 30 days** per grade: need, in stock, QC pending, coming, short, and the cheapest open PO that carries the grade.
- **Three ways to book:** click a day on the calendar, press **Schedule** on a grade, or drag a red shortage chip onto a day. All three open the **New delivery** drawer with the lines filled in.
- **Who approves a booking.** A dated PO booked by the Owner is approved at once; one booked by Planner, Store or Plant Manager goes to the Owner's PO approvals.
- **Over-release warns, then blocks.** Booking past an open PO line or its total warns. The Owner can go up to +10% with a reason. Beyond that, amend the open PO.
- **The older proposal flow is still there.** Grades with no open PO keep using the RM inward calendar, or a one-off PO.

The rest of this chapter first covers the planner, then the RM inward calendar and Expected arrivals as they were.

- **Need, stock and arrivals in one grid.** Each day's balance = the previous day's balance + counted arrivals − need, starting from usable stock now. A day below zero (or below the minimum stock) shows **Short**.
- **A proposal is not cover.** A **Proposed** arrival is not counted until the Owner approves it. After approval it counts as arriving, and it goes onto a draft PO, one PO per vendor per week, tagged **Scheduled by Owner**.
- **Stock waiting for incoming QC is not an arrival.** It is already in the store, so it counts as stock from tomorrow, never twice.
- **Expected arrivals lists only approved POs** with an open quantity, in four groups: **Overdue**, **Today**, **This week** (until Sunday) and **Later**.
- **Vendor dates are recorded, not guessed.** **Confirm** records the date the vendor gives. **Change date** needs a reason code from **Supplier schedule change**. A date can only be today or later.

## The flow

Flow diagram: Open PO to goods in the store
Steps: 1. Raise open PO (done by Owner/Purchase desk) -> 2. Approve (done by Owner) -> 3. Book delivery on the planner (done by Planner/Store/Owner) -> 4. Dated PO made - OPO/17/03 -> 5. Send to vendor (done by Purchase desk) -> 6. Gate bill, QC, GRN (done by Gate/QC/Store)
If it goes wrong after 'Book delivery on the planner': 1. Booked by the desk -> 2. Owner approves the dated PO (done by Owner) -> 3. Send to vendor
If it goes wrong after 'Gate bill, QC, GRN': 1. Part delivery -> 2. Dated PO stays Partial -> 3. Short close returns the kg to the open PO balance



Flow diagram: From shortage to goods in the store
Steps: 1. See short day (done by Planner/Store) -> 2. Add or suggest arrival (done by Planner/Store/Plant Manager) - Proposed -> 3. Approve (done by Owner) -> 4. Draft PO, Scheduled by Owner -> 5. Check & send (done by Purchase desk) -> 6. Vendor confirms date -> 7. Make GRN (done by GRN/Store)
If it goes wrong after 'Approve': 1. Desk changes qty, date, vendor or rate -> 2. Owner approves PO again -> 3. Check & send
If it goes wrong after 'Vendor confirms date': 1. Overdue - date passed -> 2. Change date with reason code (done by Purchase desk) -> 3. Make GRN


The calendar is where buying is decided; the purchase orders page is where the drafts are sent (see the Purchase orders chapter); Expected arrivals is where the store watches the trucks.

## Screen tour

### The Purchase planner (/purchase/scheduler)
[Screenshot "purchase-planner": Purchase planner with open POs, the Week calendar and the need panel]
*Figure: the Purchase planner for 29 Nov – 5 Dec 2026: open PO cards on the left with total, called off, received and balance; booked deliveries as chips on the days; and, below or beside them, the 30-day need per grade. The tab strip shows Purchase planner and RM inward calendar.*

[Screenshot "purchase-planner-month": Purchase planner in Month view]
*Figure: the Month view.*

[Screenshot "m-purchase-planner": Purchase planner on a phone]
*Figure: the planner on a phone: buttons, Week | Month, and the need cards with Schedule.*

What you see:

1. **Header buttons**: **Excel** (the month as a workbook), **RM inward calendar · propose and approve** (the older page), and **New open PO** (Planner, Store, Plant Manager, Owner).
2. **Controls strip**: **Week | Month** switch. **Week** is a rolling 7 days from today (for example "29 Nov – 5 Dec 2026"), with arrows **Previous 7 days** and **Next 7 days**; **Month** opens on the current month. **Today** brings you back, **Need window** (4, 8 or 12 weeks) and a search box "Grade, vendor or PO". The tab strip on the page has two tabs: **Purchase planner** and **RM inward calendar**; Open POs and Expected arrivals are in the sidebar.
3. **Open POs** (left): one card per active open PO with vendor, number, number of grades, valid-till date, **Total**, **called off**, **received** and **Balance** with a bar. Click a card for its page. **New open PO** at the bottom. A line shows the ones waiting for the Owner.
4. **Deliveries** (centre): a Week or Month grid. A green chip is a booked dated PO (vendor, PO number, kg, state: Approved, Confirmed, Partly received, Received, or Waiting for the Owner). A red chip with a heavy border sits on the day a grade first runs short ("Kraft 300 GSM short 3 t"). Click an empty day to book. **New delivery** at the top. **What the chips mean** explains the colours.
5. **Need · next 30 days** (right): one card per grade, short grades first. It shows need, in stock, QC pending, coming and the short kg with the date it starts. Under it: "Cheapest open PO: OPO/17 @ ₹35.35" with a **Schedule** button, or "No open PO carries this grade" with links to **New PO** (a one-off PO) and the **RM inward calendar**. "Covered for 30 days" in green when nothing is short. An amber note counts order lines with no approved spec; their paper is not counted.
6. **Delivery sheet** (click a green chip): the PO, vendor, open PO, **Ordered**, **Received**, **Still to come**, its lines and a **Move this delivery** box (**New date**, **Move…**).
7. **New delivery drawer**: **Open PO** pick (only open POs that carry the grade), **Delivery date**, **Grades on this open PO** with a tick, **Quantity · kg**, **Rate · ₹ / kg** (from the open PO), **Slitted width**, **Reel diameter**, COBB and a **Note for the vendor**; the bottom says "Within the open PO." or the over-release warning, and the button is **Book and approve** (Owner) or **Send to the Owner**.

### The RM inward calendar (/purchase/scheduler/calendar)

[Screenshot "rm-calendar": RM inward calendar with four summary tiles, view controls, colour legend and the week grid]
*Figure: The RM inward calendar on 31 Oct. Buttons: Excel, Suggest arrivals, Add arrival. Tiles: Short materials · Paper 8 (first: Kraft 350 GSM on 31 Oct, 10 in all classes), Waiting for you 2 (35 kg proposed), Drafts to send 13, Arriving in 7 days 3,096.5 kg. Below: window and view switches, class tabs with short counts, the colour legend, an amber "Need is not fully known" bar, and the week grid starting Today 31 Oct. A floating bar says "2 arrivals waiting for your approval" with a Review button.*

What you see:

1. **Header buttons**: **Excel** (download the view or import a schedule workbook), **Suggest arrivals** and **Add arrival**. Roles that cannot propose (GRN, Admin) see **Excel** and **Expected arrivals** instead.
2. **Tiles**: **Short materials** (for the chosen class, with the first short material and date; click to open it), **Waiting for you** (Owner) or **Waiting for the Owner** (others; click to review), **Drafts to send** (opens the scheduled drafts queue) and **Arriving in 7 days** (approved and on POs; stock in QC not included).
3. **Window**: **4 weeks**, **8 weeks** (default) or **12 weeks**. **View**: **Week**, **Month** or **List** (phones open in List). **Search material or code**.
4. **Material class tabs**: **Paper**, **Chemicals**, **Packing**, **All**, each with a count and a "short" badge.
5. **Legend** (click **Explain** for the meanings): **Proposed** (dashed; not counted), **Approved** (counted as arriving), **On PO** (on a PO not yet sent), **Sent**, **Confirmed** (vendor confirmed the date), **Received** (GRN done), **Overdue** (date passed; counted on today), **PO rejected** (struck through; not counted), **Short** and **Need**.
6. **Need is not fully known** bar: order lines that could not be counted, materials with no stock item to plan against (with a link to link them in Items) and other notes. Click **Details**.
7. **Week grid**: one row per material with stock now ("0 kg usable"), one column per day. Each cell shows the need ("Need 317 kg, all of it late"), arrival chips and the balance. Late need (due before today) sits on today. Use the arrows to move week by week. Click a cell to open the material's day sheet. You can drag an arrival chip to another day.
8. **Owner bar** (Owner only, floating at the bottom): "2 arrivals waiting for your approval · 2 need a vendor before approval" with **Review**.

The **material sheet** (opened from a cell or list row) shows the day: **Need that day**, **Arriving (counted)**, **Balance at day end**, **If proposals approved**, **Usable stock now**, **Waiting for QC** (and from which day it counts) and the window totals. It lists where the need comes from (Planned on the floor, Released card not planned yet, Order line due not released, Customer call-off) and each arrival with its PO and state. The **Add an arrival** form inside it has **Material**, **Arrives on**, **Quantity** (with the short amount as a hint), **Vendor** (hint: last vendor) and **Note**.

[Screenshot "expected-arrivals": Expected arrivals with four bucket tiles and the overdue list with Change date, Add date and Make GRN buttons]
*Figure: Expected arrivals. Tiles: Overdue 13 (1,920 kg), Today 9 (722 kg · 85 pcs), This week 0 (Until Sunday), Later 26 (1,675.5 kg · 524 pcs). The Overdue · 13 list shows rows such as "Thu 1 Oct · Kraft 230 GSM · Overdue · 100 kg still to come · Shree Kraft Mills · RP-PM/22" with Change date and Make GRN, and other rows with Add date and Make GRN.*

What you see:

1. **RM inward calendar** button (top right).
2. **Bucket tiles**: **Overdue**, **Today**, **This week**, **Later**: number of rows and the open quantity per unit. Click a tile to jump to its list.
3. **Bucket lists**: each row shows the day ("Thu 1 Oct", in red when overdue) and full date ("· no date on PO" when the PO has no dated row), the material name and code, a state chip, "100 kg still to come" (with what was already received), the vendor and the PO number (a link for the desk).
4. **Row buttons**: **Confirm** (or **Add date** when the PO line has no dated row yet), **Change date** and **Make GRN**. A confirmed row shows only Change date and Make GRN.
5. **Confirm / Change date form** (opens under the row): **Date the vendor gives** or **New date**, **Note** (optional) or **Why it moved** (required: a code from **Supplier schedule change**, with a note), **Save** and **Close**.
6. **Add a delivery date to a PO** (folded panel at the bottom, desk roles): for hand-made POs and split deliveries. Fields **Purchase order**, **Material** (shows the open quantity), **Quantity**, **Arrives on**, **Vendor confirmation** (Not confirmed yet / Vendor confirmed) and **Save delivery date**.

## Step by step

### How to see what to buy (planner)
1. Open **Purchase planner**. Look at **Need · next 30 days** on the right. Short grades are first, with the date they run short.
2. Read **Open POs** on the left: a grade can be booked only from an open PO that carries it. The card under a short grade names the cheapest one.
3. Use the search box to narrow to one grade, vendor or PO, and **Week** or **Month** to see booked deliveries.

### How to book a delivery from an open PO
Roles: Planner, Store, Plant Manager, Owner, Admin.

1. Start in one of three ways: click a day on the calendar (or **New delivery**); press **Schedule** on a grade; or drag a red shortage chip onto the day you want. If no open PO carries the grade, the page says so and offers a one-off PO or the RM inward calendar.
2. In the **New delivery** drawer pick the **Open PO** (if more than one carries the grade), check the **Delivery date**, tick the grades for this delivery and type the **Quantity · kg** for each ticked grade. The **Rate · ₹ / kg** comes from the open PO; **Slitted width**, **Reel diameter** and COBB come from the paper master and can be edited for this delivery.
3. Add a **Note for the vendor** if needed. Read the line at the bottom: "Within the open PO." or a warning.
4. Owner: press **Book and approve**. The dated PO is made and approved at once ("Approved; send it to the vendor."); send it from the PO page. Anyone else: press **Send to the Owner**. It waits in PO approvals and is sent to the vendor once he approves it.
5. If a grade has no rate on the open PO, the drawer says **Rate needed**; the Owner must amend the open PO before the PO can be approved.

### How to book past the open PO (over-release)
1. When the kg are more than an open PO line or its total, the drawer shows a warning with the numbers (for example "Kraft 350 GSM: 2,000 kg over the open PO line …; +10% allows …").
2. The Owner picks **Why call off more than the open PO** (reason list **Open PO amend / extra call-off**, for example OA-EXTRA-NEED) and presses **Book and approve**. This works up to +10%.
3. Beyond +10%, or for anyone but the Owner, the drawer says "Only the Owner can call off more than the open PO. Ask him, or amend the open PO first." Amend the open PO (Purchase orders chapter), then book.

### How to move a booked delivery
Roles: Planner, Store, Plant Manager, Owner.

1. Drag the green chip to another day, or click it and use **Move this delivery** with **New date** and **Move…**.
2. A box **Move this delivery?** asks why. Pick the reason from **Supplier schedule change** and press **Move…** (or **Keep the date** to cancel).
3. The PO gets a new revision with the new date. If it had been sent to the vendor, send it again. A delivery that is received or closed cannot be moved.

### How to see vendor on-time performance
1. Open **Purchase reports › Vendor on-time deliveries**. Pick **From month**, **To month** and optionally one vendor.
2. Per vendor and month the table gives the dated POs due, how many came on time and in full (**On time in full**), **Late**, **Short**, **Not delivered** and **Still open**. Only kg that QC accepted count. Dated POs that were moved into another delivery (one truck), closed early, made at the gate, or not yet approved are not in the counts; they appear in the notes under the table. **Unscheduled** counts the dated POs made at the gate for material that came unbooked. The top shows the **OTIF over the range**. The current month's row reads "<Mon YYYY> so far".

### How to use the RM inward calendar (older proposal flow)
The tasks below this heading belong to the RM inward calendar at /purchase/scheduler/calendar. Use it for grades that no open PO carries, to propose an arrival and have the Owner approve it into a draft PO.

### How to read whether a material is short
1. Open **RM inward calendar**, pick the class tab (for example **Paper**) and the window.
2. Look at the **Short materials** tile, or the red **Short** cells in the grid. In **List** view the **Runs short** column gives the first short day.
3. Click the material to open its sheet. Compare **Balance at day end** with **If proposals approved** to see whether the proposals already waiting would fix it.

### How to propose an arrival
Roles: Planner, Store, Plant Manager, Owner.

1. Click **Add arrival** (or **Add an arrival** inside a material sheet).
2. Pick the **Material**, the **Arrives on** date (today or later) and the **Quantity**. The hint shows how much is short.
3. Pick the **Vendor**. The hint shows the last vendor. An arrival can be proposed without a vendor, but it cannot be approved until it has one.
4. Add a **Note** if useful (truck, grade, reason) and click **Propose arrival**. The chip shows **Proposed** and the Owner gets a notice.
5. The Owner sees an extra button, **Add and approve**, which proposes and approves in one step.

### How to use Suggest arrivals
1. Click **Suggest arrivals**. The system works out "Arrivals that close the shortages": each shortage gets an arrival the day before, enough for the following week, rounded up to the minimum order and order multiple, from the last vendor.
2. Each suggestion shows the material, quantity, date, vendor ("no vendor yet" in amber) and, where relevant, "order by …" or "late to order (lead time)" in red.
3. Untick any you do not want and click **Add N as proposals**. Nothing is saved until you click this button.

### How to import a schedule from Excel
1. Click **Excel** › **Import a schedule workbook** and choose the .xlsx file. The first dated block is read: one column per material (its code) and one row per date.
2. Match any column the system did not recognise (**Match a material…** or **Leave this column out**) and pick the unit the sheet uses (a kg column is never added to pieces). Past dates are left out.
3. Confirm. Every quantity becomes a proposed arrival for the Owner. **Download this view** gives the current grid as Excel.

### How to approve arrivals (Owner)
1. Click **Review** on the Owner bar, the **Waiting for you** tile, or **Review on the calendar** on PO approvals.
2. In the review sheet, pick a vendor for any arrival that has none ("Pick a vendor to approve it").
3. Click **Approve all**, or approve one week from the week grid. The message says, for example, "2 arrivals approved. 1 PO draft ready to send: RP-PM/55 (Bharat Paper Mills)", with a link **Open drafts to send**. Arrivals that could not be approved are listed with the reason ("needs a vendor", "was cancelled", "not an active vendor of this plant").
4. Arrivals of the same vendor in the same week go on one draft PO. The rate is the vendor's last Owner-approved PO rate for that material, else the RM costing base rate, else "Rate needed".

### How to move or cancel an arrival
1. Drag the chip to another day, or open it in the material sheet and change **Arrives on** or **Quantity**.
2. A proposal changes freely. An approved arrival can be changed only by the Owner. An approved arrival keeps its vendor; to change vendor, cancel it and propose a new one.
3. If the PO was already sent, the system asks "PO already sent — change the PO?". **Change the PO** makes a new PO revision with the new date (quantities and rates stay approved); send it to the vendor again. **Keep the date** leaves it.
4. After the PO is approved, the quantity is fixed on the calendar; change it on the PO itself (Edit / vendor change), which goes to the Owner again.
5. To cancel an arrival, open it in the material sheet, pick **Reason to cancel (only for Cancel arrival)** from **Supplier schedule change**, and click cancel. The message says "Kraft 230 GSM arrival of 6 Nov cancelled."

### How to confirm or change a vendor's date
Roles: Store, Planner, Plant Manager, Owner.

1. Open **Expected arrivals** and find the row.
2. Click **Confirm**, set **Date the vendor gives** (today or later), add a note such as "Confirmed on call", and click **Save**. The chip becomes **Confirmed**.
3. If the date moves, click **Change date**, set **New date**, pick **Why it moved** (SCH-SUPPLIER-DELAY Supplier asked to delay, SCH-PLAN-CHANGE Production plan changed, SCH-STOCK-OK Enough stock in hand, SCH-TRANSPORT Transport problem, SCH-RATE Rate or terms under discussion, SCH-OTHER), add a note such as "Mill shut, truck late" and click **Save**.

### How to make a GRN from an arrival
Roles: GRN, Store, Plant Manager, Owner, Admin.

1. When the truck arrives, click **Make GRN** on the row (Expected arrivals, the PO's delivery dates, or the calendar sheet).
2. Goods inward opens with the vendor, the PO and the material line already filled. Continue as in the Goods inward chapter. The received quantity fills the oldest open date first.

## Rules the system enforces
- **BLOCKS:** a delivery can only be booked from an **active** open PO that carries the grade; kg must be entered for every ticked grade; a delivery date is required; the date cannot be in the past.
- **WARNS / BLOCKS:** booking past an open PO line or its total warns. The Owner may go up to +10% with a reason from **Open PO amend / extra call-off**; beyond +10%, or for anyone else, it is refused until the open PO is amended.
- **AUTOMATIC:** an Owner's booking is approved at once; a booking by anyone else is a draft in the Owner's PO approvals. A dated PO takes its rate from the open PO; no dated PO is approved with a zero rate.
- **WARNS (valid till):** booking or moving a delivery past the open PO's valid-till date still works, with a warning and a flag; the Owner extends the date with Amend.
- **BLOCKS:** a rate takes at most 2 decimals and kg at most 3. An Owner booking at a rate other than the open PO's needs **Why a rate other than the open PO's**; the reason is saved on the PO and in the open PO history.
- **AUTOMATIC:** the planner's **Cheapest open PO** lists only open POs with kg left, shows the kg left, and says "rate not agreed yet" when there is no rate.
- **AUTOMATIC:** a moved delivery makes a new PO revision and records the reason; a sent PO must be sent again. Received or closed deliveries cannot be moved.
- **AUTOMATIC:** called off, received and balance on the open PO update from its dated POs; a short closed dated PO gives its unreceived kg back to the balance.
- **WARNS:** the planner warns when a PO line's COBB differs from the master band, and counts order lines with no approved spec (their paper is not in the need).
- The next rules belong to the RM inward calendar and Expected arrivals.
- **BLOCKS:** only the Owner approves arrivals (an Admin alone cannot). Proposing is for Planner, Store, Plant Manager and Owner.
- **BLOCKS:** an arrival needs a quantity above 0 and a date of today or later ("Arrival 1: pick today or a later day"). Arrivals without a vendor are skipped at approval ("… needs a vendor").
- **BLOCKS:** "Only the Owner can change an approved arrival." "An approved arrival keeps its vendor. Cancel it and propose a new one for the other vendor."
- **BLOCKS:** once the PO is past draft, the quantity cannot change on the calendar ("… is past draft. Change the quantity on the PO itself (Edit / vendor change), which goes to the Owner again.").
- **BLOCKS:** a vendor date in the past is refused ("… has passed. Pick today or a later day."). **Change date** and **Cancel arrival** need a **Supplier schedule change** code (OTHER needs a note of at least 5 characters).
- **BLOCKS:** vendor confirmation is for approved POs: "Send the approved PO to the vendor first; the vendor confirms an approved PO." Delivery rows cannot add up to more than the PO line's open quantity.
- **ASKS:** moving an arrival on a sent PO asks "PO already sent — change the PO?" before making a new revision.
- **AUTOMATIC:** balance per day; late need placed on today; overdue arrivals counted on today; QC-pending stock counted from tomorrow; received goods counted as stock only once; packing material (boxes, plastic, fadda) for a card counts as needed until its Packing step closes.
- **AUTOMATIC:** approval places arrivals on one draft PO per vendor per week and fills the rate as described above. A rejected PO's arrivals stop counting as cover until it is revised and approved.

## Sample
**Planner.** On 1 Dec 2026 the Owner has open PO **OPO/17** with Bharat Paper Mills: 6 grades, total 1,50,000 kg, called off 64,000, received 40,000, balance 86,000 kg. The right panel shows **Kraft 350 GSM 400+ PB**: need 38.0 t, in stock 14.1 t, QC pending 2.0 t, coming 20.0 t, short 1.9 t from 3 Dec, cheapest open PO OPO/17 @ ₹35.35. Store presses **Schedule**, picks Thu 4 Dec, and books 12,000 kg of that grade and 8,000 kg of Kraft 350 GSM 300 PB (₹31.85). The drawer reads "Within the open PO." Store presses **Send to the Owner**. The Owner approves; the dated PO is **OPO/17/03** (its badge reads "From open PO OPO/17"), total 20,000 kg, ₹6,79,000 (12,000 x 35.35 = ₹4,24,200 plus 8,000 x 31.85 = ₹2,54,800). The truck brings 9,000 kg on 4 Dec; the line goes Partial. The vendor will not send the rest: the plant head short closes OPO/17/03 and the 11,000 kg go back to the OPO/17 balance to be booked again.

**Older calendar.**
On 31 Oct the Planner opens **Paper** on the calendar. **Kraft 350 GSM** shows 0 kg usable, need 317 kg on today (all of it late) and **Short from 31 Oct**. She clicks **Suggest arrivals**; the suggestion is 450 kg on 3 Nov from Bharat Paper Mills (rounded up to the 50 kg order multiple). She adds it as a proposal. The **Waiting for you** tile on the Owner's screen goes to 1.

The Owner clicks **Review** and **Approve all**: "1 arrival approved. 1 PO draft ready to send: RP-PM/55 (Bharat Paper Mills)." The rate comes from the last approved PO, ₹47.25 / kg. Store opens **Scheduled drafts to send**, clicks **Check & send** › **WhatsApp**. Bharat Paper Mills says 4 Nov; Store records it with **Confirm**. On 4 Nov the row is under **Today** in Expected arrivals; GRN clicks **Make GRN**.

| Day | Need | Counted arrivals | Balance at day end |
|---|---|---|---|
| Sat 31 Oct | 317 kg | 0 | −317 kg (Short) |
| Wed 4 Nov | 120 kg | 450 kg | 13 kg |

## Common questions
**Q: Why can't I book on this vendor?** A: The vendor is switched off in the vendor master. Switch it on, or book on another open PO.

**Q: The planner says "Cheapest open PO … rate not agreed yet".** A: The open PO carries the grade but has no rate yet. The planner lists only open POs that still have kg left and shows the kg left. Amend the open PO to add the rate.

**Q: I booked a delivery at a different rate.** A: Only the Owner can. The drawer asks **Why a rate other than the open PO's**; the reason is saved on the PO and in the open PO history, and the open PO keeps its own rate.

**Q: The open PO's valid-till date has passed.** A: Booking or moving a delivery past it still works, with a warning and a flag. The Owner extends the date with **Amend**.

**Q: Where did the RM inward calendar go?** A: It is still there: the tab **RM inward calendar** on the planner, or /purchase/scheduler/calendar. It is for proposing arrivals of grades that no open PO carries. Old links with the review view open it directly.

**Q: Schedule says "No open PO carries this grade".** A: Raise an open PO that includes the grade, or make a one-off PO from **Create purchase order**, or propose an arrival on the RM inward calendar.

**Q: I booked a delivery but cannot send it to the vendor.** A: You are not the Owner, so it waits in PO approvals. Once approved, send it from the PO page.

**Q: The drawer says "Rate needed".** A: The open PO has no rate for that grade. The Owner amends the open PO and adds the rate; no PO is approved with a zero rate.

**Q: Can I drag a delivery that already arrived?** A: No. Received or closed deliveries cannot be moved.

**Q: A truck brought the next delivery too.** A: Use **Pull next delivery into this PO** on the goods inward screen (Goods inward chapter).

**Q: The vendor on-time report shows "Unscheduled".** A: Those are dated POs made at the gate with **Make dated PO from open PO** for material nobody booked.

**Q: I proposed 500 kg but the balance did not change. Why?** A: A proposal is not counted until the Owner approves it. Look at **If proposals approved** in the material sheet to see the effect.

**Q: Reels are in the store but the calendar still says short. Why?** A: Reels waiting for incoming QC count from tomorrow, not today. If QC rejects them they never count. Ask QC to inspect them.

**Q: Why can't I approve arrivals?** A: Only the Owner approves arrivals. Admin and the desk can pick a vendor for an arrival so it is ready for him.

**Q: The Owner approved arrivals but nothing came to the vendor.** A: Approval makes a draft PO. The desk must still open **Scheduled drafts to send** and click **Check & send**.

**Q: What does "Need is not fully known" mean?** A: Some order lines could not be turned into material need, or a material has no stock item linked. Click **Details**; link missing materials in Inventory › Items.

**Q: An arrival shows "Overdue". Is it still counted?** A: Yes, an overdue arrival that is not received is counted on today. Chase the vendor and use **Change date**, or make the GRN if the goods came.

**Q: A row in Expected arrivals shows "Add date" instead of "Confirm".** A: That PO line has no dated delivery row yet. **Add date** creates one with the date the vendor gives.

**Q: Why is my approved PO not in Expected arrivals?** A: Only approved and partly received POs with an open quantity are listed. A draft or a PO waiting approval is not expected yet.

## Related chapters
- Purchase orders, PO approvals and requisitions
- Goods inward, GRN register and labels
- Inventory, material items, manual FG, stock alerts and RM costing
- Planner (where the need comes from)
- Incoming QC

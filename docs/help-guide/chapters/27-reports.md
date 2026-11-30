# Reports

> **What it is:** the read-only report pages that show how the plant, the orders, the stock and quality are doing, with links back to the records behind every figure.
> **Who uses it:** Owner and Admin (all reports); Plant head, Plant Manager, Planner, Sales, Store, Dispatch, QC and Inward QC (the reports of their area).
> **Where:** Sidebar > Reports > **All reports** (15 reports). The Owner lands on the **Owner daily pack** (/reports/owner) after signing in.

## At a glance
- **Reports never change data.** They read orders, job cards, floor logs, stock and QC records. To fix a number, fix the record it comes from.
- **Every report works on the plant chosen at the top bar.** Owner and Admin can pick a plant or all plants.
- **One period picker on every report (30 Nov 2026, second release).** **This month** is the default. Others: **Today**, **7 days**, **30 days**, **Last month**, **Quarter** and **Custom** (From / To). The period is kept in the address of the page, so a link or a bookmark opens the same period. (Before 30 Nov 2026 each report had its own buttons and some were fixed to 7 or 30 days.)
- **Every figure is tagged** **Now** (right now, such as open orders and stock) or the period it covers. Period figures show a compare, for example **▲ 12% vs Oct**, against the period before of the same length.
- **Honest grey figures:** a figure that cannot be measured yet shows grey **Not measured** or **Count needed**, with where to fix it. It is never a false 0.
- **ⓘ on every figure** says how it is worked out, its period and when it was calculated. **Tap a figure or a row** to see the rows behind it. If part of a report fails, that part shows **Couldn't load · Retry**.
- **Excel and print on every report; phone layout.** Motion (chart draws, counting numbers) switches off when your device asks for reduced motion.
- **15 reports** (was 23). Old addresses still open the page that took them over (see "The 15 reports").
- **Earlier notes still true:** **Vendor on-time deliveries** and eight **Transport reports** (29 Nov 2026); **Employee performance** from the operator chosen on every floor log (1 Nov 2026). Reasons show the label of the reason code that was picked.

## The flow
```flow
title: From the floor to a report
Record work [Sales/Operator/QC/Store] (orders, runs, checks, issues) -> Records saved -> Report reads them (for the chosen plant and period) -> Tap a figure -> The rows behind it open -> Open the source record
```

```flow
title: Plan against the floor log
Planner places slot [Planner] -> Floor logs run [Operator] -> Run matched to slot (same day, shift, machine) -> As planned or Different -> Plan vs actual
after Planner places slot: No entry for 36 h -> Planned, not run (card back to queue)
after Floor logs run: No slot yet -> Run before planning
```

```flow
title: From the operator to Employee performance
Operator picked on the run [Operator] (stage department only) -> Run saved (made, rejected, QC readings) -> Employee performance adds it up -> Tap an operator -> Runs behind the figure -> Open job card
```

Reports only read what the desks record. Plan vs actual compares the planner's slots with the job card log; the log is the truth, and the plan never blocks the floor.

## The 15 reports
Each opens from **Reports > All reports**. You see only the reports of your role.

| # | Report | What it answers | Who |
|---|---|---|---|
| 1 | **Owner daily pack** | The board pack: today, the period, decisions waiting | Owner, Admin, plant head |
| 2 | **Sales** | Booked and dispatched, on time in full, late orders, lead time | Sales, Plant Manager, Owner, Admin |
| 3 | **Customer 360** | Which customers carry the business, which are at risk | Sales, Plant Manager, Owner, Admin |
| 4 | **Production** (tabs Output, Machines, Operators, Stopped, Entry delay) | What each stage and machine made, what stopped | Plant Manager, Planner, Owner, Admin |
| 5 | **Plan vs actual** | Did the floor run in its planned slot | Plant Manager, Planner, Owner, Admin |
| 6 | **Employee performance** | What each operator made and how good it was | Owner, Admin, Plant Manager, Planner |
| 7 | **Tooling** | Which tools exist, where, how much each made | Plant Manager, Owner, Admin |
| 8 | **Material check** (was Variance, `/reports/variance`) | Issued against the recipe, material by material | Plant Manager, Planner, QC, Owner, Admin |
| 9 | **Quality** | First pass per check point, holds, complaints | QC, Inward QC, Plant Manager, Planner, Owner, Admin |
| 10 | **Suppliers & paper** (was Supplier & reels / Loss) | Per mill: received, first pass, weight short, on time, ₹/kg | Store, Plant Manager, Owner, Admin |
| 11 | **Purchase registers** | The period's purchase rows | Purchase roles |
| 12 | **Stock overview** | Stock now, with Fast and slow movers | Store, Planner, Plant Manager, Owner, Admin |
| 13 | **Slitting** | Reels sent to the slitter and what they became | Store, Plant Manager, Planner, Owner, Admin |
| 14 | **Dispatch** | Pcs and ₹ per day or week, challans, waiting at the gate | Dispatch, Sales, Owner, Admin |
| 15 | **Transport reports** | Cost per customer, vehicle and km | Plant Manager, Transport, Accounts, Owner, Admin |

**Exceptions** is one page (the two old Exceptions pages are joined).

### Where the old addresses open now
Saved shortcuts, bookmarks and links keep working. An old address opens the page that took it over.

| Old report | Opens now |
|---|---|
| Intelligence (/analytics), the operating dashboard, Plants | **Owner daily pack** (Owner, Admin, plant head); **All reports** for other roles |
| Throughput, Operations command | **Production** |
| Planning performance | **Plan vs actual** |
| Sales analytics (Sales pulse) | **Sales** |
| The two Exceptions pages | **Exceptions** (one page) |
| Inventory intelligence (/reports/inventory) | **Stock overview**, section **Fast and slow movers** |
| Supplier & reels, Loss (/reports/loss) | **Suppliers & paper** |
| Variance | **Material check** |

## Screen tour

The screenshots of the pages that were joined or redone are not shown here; they will be retaken for the new pages.

### Owner daily pack (/reports/owner)
**Question:** how is the business doing today and this period, and what needs my decision? **Who:** Owner, Admin and the plant head. It **opens first after the Owner signs in**.

What you see, top to bottom:
1. **Today in one line**: packed, dispatched, booked, stopped and late, each with a compare to yesterday.
2. **The period** (the picker, This month by default), then the figures in three groups: **orders and money**, **the floor**, and **quality and stock**. Every figure of the old Intelligence page and the old pack is kept. Each is tagged Now or the period and compared with the period before.
3. **Needs your decision**: a list of what is waiting, with **who acts** on each.
4. **Machine use** shows grey **Not measured** until floor runs have start and end times (see "Known limits").
5. **Plants side by side** on **All plants**.
6. **Export PDF** and the emailed pack follow the screen on **two A4 pages**. **Open printable pack** prints the same.
Tap any figure to see the rows behind it.

### Sales (/reports/sales)
**Question:** how is order flow and delivery? **Who:** Sales, Plant Manager, Owner, Admin.
- **Booked** and **dispatched**, in ₹ and pcs.
- **On time in full** against the **95% target**.
- **Late orders**, oldest first.
- **Lead time** split into order to released and released to last dispatch, in words such as "half in X days, slowest tenth over Y".
- The **Cancelled / short-closed by reason** panel and the **Top customers** and **Top SKUs** panels are described below under "Cancelled / short-closed by reason".

### Customer 360 (/reports/customer-360)
**Question:** which customers carry the business, and which are at risk? **Who:** Sales, Plant Manager, Owner, Admin. It covers the **last 3 months** and **every customer**.
- A **risk badge in words**: **At risk** = 3 or more late orders, or 1 late order with on time below 75%. **Watch** = 1 late order, or on time below 90%.
- **Tap a customer** to see month by month, open orders with their stage, dispatches, sizes and quality. The link opens the same customer when you share it.

### Production (/reports/production)
**Question:** how much did each stage and machine produce, and what stopped? **Who:** Plant Manager, Planner, Owner, Admin. Tabs: **Output**, **Machines**, **Operators**, **Stopped**, **Entry delay**. It takes over Throughput and Operations command.
- **Output**: one chart per stage **in its own unit** (bamboos for winding and oven, pcs for process and packing), with the **plan line**. Units are never added.
- **Machines**: machine use. It reads **Not measured** until floor runs have start and end times.
- **Operators**, **Stopped** (work that is stopped) and **Entry delay** (how late stage output is entered).

### Plan vs actual (/reports/plan-vs-actual)
**Question:** did each floor run happen in its planned slot? **Who:** Plant Manager, Planner, Owner, Admin. It takes over Planning performance.
- **Done in their slot** against the **92% target**.
- **Needs a look** comes first. Runs that were **as planned** are folded into a count.
- Each run is compared with the slot in force when it was entered. It is **As planned** when the day, shift and machine match and, if card times were written, the times sit inside the planned shift. **Different from plan** covers later, earlier, another shift, another machine or outside the shift time. **Run before planning** means the stage had no slot when the run was entered. **Planned, not run** lists slots that passed with no entry for 36 hours.

### Employee performance (/reports/employees)
**Question:** what did each operator make, and how good was it? **Who:** Owner, Admin, Plant Manager, Planner.
- **Winding and oven bamboos are never added** to process pieces; each stage keeps its own unit.
- **Tap a person** to see the runs behind the figures, and tap a job card to open it.
- Per operator and stage: Runs, Made, Good, Rejected, Reject %, Flagged QC, Shifts and Last activity. Reject % = rejected ÷ made in the stage's unit. Flagged QC counts readings outside the band; they never held anything. The department filter reads Masters › Employees.

### Material check
**Question:** did we use what the recipe says? **Who:** Store, Plant Manager, Owner, Admin. It was called **Variance** (the old address still opens it).
- Each material shows **Counted** or **Count needed**.
- **Until the month-end count is entered**, the issued-against-recipe gap is **grey and provisional**, with the reasons listed, for example "reels sent to the slitter with no slitting card" or "the recipe names other paper".
- kg and pcs are never added together.

### Quality (/reports/quality)
**Question:** how often is work right the first time, and where does it fail? **Who:** QC, Inward QC, Plant Manager, Planner, Owner, Admin.
- **First pass per check point** against the **95% target**.
- **What fails most**, then **holds** and **complaints**.
- Only the **first** check of a batch or lot counts toward first pass; a re-check never raises the rate. Readings that are only recorded (no band set) never count as a failure.
- The compare with the period before is fetched separately, so it can appear a moment after the figures.

### Suppliers & paper (/reports/loss)
**Question:** which mills deliver good paper on time? **Who:** Store, Plant Manager, Owner, Admin. It was Supplier & reels / Loss.
Per mill: **received kg**, **first-pass QC**, **weight short**, **on time** against dated POs and **₹ per kg**. **Tap a mill** for grades, GRNs and reels.

### Purchase registers
A **preview** of the period's rows shows on screen. **Excel, CSV and the prints carry the whole register.** On **All plants** it asks you to pick a plant.

### Stock overview (Stores)
Described in the chapter Inventory and alerts. The old Inventory intelligence report is now its **Fast and slow movers** section.

### Slitting (/reports/slitting)
**Question:** what did each reel sent to the slitter turn into? **Who:** Store, Plant Manager, Planner, Owner, Admin.
- **Cards still to write** come first, **grouped**, with their **age**.
- **Coils** and **wastage** show **Not recorded** until the slitting card is written.
- **Wastage %** = wastage kg ÷ the issued kg of the reels whose card is written. Pending reels are left out of the % but counted in paper issued. In By paper, wastage above 3% is red. **Write pending slitting cards** opens Reel & coil issue.

### Dispatch (/reports/dispatch)
**Who:** Dispatch, Sales, Owner, Admin. **Pcs and ₹ per day or week**, **challans**, **on time**, and **waiting at the gate**, earliest due first.

### Exceptions
One page that joins the two old Exceptions pages. Open it from All reports.

### Vendor on-time deliveries (/purchase/reports/vendor-on-time)
**Question:** did each vendor deliver the dated POs on time and in full? **Who:** Planner, Store, Plant Manager, Owner, Admin. **Filters:** **From month**, **To month**, one vendor or **All vendors**. The From month cannot be after the To month.
For each vendor and month: dated POs due, **On time in full** (the share received on or before the delivery date and in full), late, short, **Still open**. **Unscheduled** counts dated POs made at the gate for material nobody booked, apart from the others. The top shows **OTIF over the range**. The current month's row reads "<Mon YYYY> so far" (the To field hint says "this month, so far"), because deliveries are still due. Dated POs come from open POs booked on the Purchase planner.

### Transport reports (/transport/reports)
**Question:** what does our own and hired transport cost, per customer, per vehicle and per km? **Who:** Plant Manager, Transport, Accounts (read only), Owner, Admin. **Filters:** period (This month by default or From / To), **All vehicles** or one vehicle, and for the customer report **Cost basis**: **Running cost** (default) or **Full cost (with maintenance at ₹/km)**. **Download Excel** is on each report. A **Read with these notes** box lists plain caveats such as a vehicle with no fuel entries in the period. Reports are read-only. Details and formulas are in the Transport and vehicles chapter. The eight reports:

| Report | Question and formula |
|---|---|
| **Transport cost ₹/kg per customer** | Each trip's cost is shared over its challans by kg. Company trip: actual km × the vehicle's fuel ₹/km of the month + trip expenses (+ maintenance ₹/km in full cost). Transporter trip: the freight. Customer pickup: ₹0. Result per customer: trips, kg, ₹, ₹/kg. |
| **Monthly cost per vehicle** | Fuel + maintenance + spares + other costs + trip expenses + incentives = total, against km, ₹/km, kg carried, ₹/kg. |
| **Vehicle mileage** | Month km (odometer) ÷ fuel filled that month, km/L or km/kg. Blank when no fuel was entered. 120 km on 12 L is 10 km/L. |
| **Km run per vehicle** | Sum of actual trip km; **Unlogged km** (gap between one closing km and the next opening km) shown apart; trips over route. |
| **Driver benefit** | Incentives, helper pay and food per vehicle, split by driver. |
| **Vehicle maintenance history** | Services, spare changes and other costs with their parts. |
| **Tyre life** | Km run per tyre and position since fitting, and ₹ per 1,000 km. |
| **Transporter payable** | Freight per transporter per month with trip, LR and bill numbers. |

![Alt: Vendor on-time deliveries report](../screens/vendor-on-time.jpg)
*Figure: Vendor on-time deliveries: From month, To month (hint: this month, so far) and Vendor, six tiles (Due, On time in full, Late, Short, Still open, Unscheduled), the OTIF line labelled for the current month so far, and the definitions at the bottom. This copy shows the empty state when no dated PO is due.*

### Tooling (/reports/tooling)
![Tooling ledger with definitions, available assets, grinding cycles and output](../screens/report-tooling.jpg)
*Figure: The Tooling Ledger. Tiles: Active definitions 16 (visible in spec dropdowns), Available assets 1 (ready for issue), Grinding cycles 0 (blade assets outside), Actual output 0 (recorded against QR assets). A Category Status Matrix (Blade 8, Holder 2, Notch 4, V + Flat 2, all ACTIVE) and a Top Usage panel are shown.*

**Question:** which tools exist, where they are, and how much each produced. **Who:** Plant Manager, Owner, Admin. **Manage tools** opens the Physical tools master. Panels: **Category Status Matrix**, **Top Usage**, **Asset output by category** (Assets, Available, Issued, Grinding, Scrap, Actual output), **Lifetime output by physical tool**, **Output by blade grinding version** (each grinding return starts a new version) and **Recent Tool Trace**. Output is the real completed-stage output from QR asset usage; planned qty is never used in its place.

### Cancelled / short-closed by reason
![Alt: Cancelled / short-closed by reason panel on Sales pulse with filters, view buttons and the reason table](../screens/sales-closures-by-reason.jpg)
*Figure: The Cancelled / short-closed by reason panel. Filters From, To, kind (Cancelled and short-closed / Cancelled / Short-closed) and customer; view buttons By reason, By customer, By month and Reason × customer × month; a table with Reason, Orders, Cancelled, Short-closed and Pcs lost with a bar for the lost pcs, and the hint "Click a reason to open those orders in the sales order register."*

**Cancelled / short-closed by reason** has its own period (**From** / **To**, default the last 180 days), unlike the rest of Sales pulse. "Orders cancelled or short-closed in the period, by reason, customer and month. Pieces lost: the whole order for a cancel, the dropped balance for a short close." Filters: kind (**Cancelled and short-closed**, **Cancelled**, **Short-closed**) and **All customers** or one customer. Views: **By reason**, **By customer**, **By month** and **Reason × customer × month**. Columns: **Reason** (label and code), **Customer**, **Orders**, **Cancelled**, **Short-closed**, **Pcs lost**. Clicking a reason opens the Orders list filtered by that reason. A customer not in the masters shows as "Customer not in masters".

*This panel is written as it was before the second release of 30 Nov 2026; its period and place may differ on the new Sales page.*

## Step by step

### How to read the figures (30 Nov 2026)
1. Click **ⓘ** beside a figure to see how it is worked out, the period and the time it was calculated.
2. The tag on a figure says **Now** (stock, open orders; it does not change with the period) or the period it covers. A period figure shows a compare such as **▲ 12% vs Oct** against the period before of the same length.
3. A grey **Not measured** or **Count needed** means the figure cannot be worked out yet. The text beside it says where to fix it. It is not a zero.
4. **Stock value** is in ₹ and split by type (paper, adhesive, parchment, packaging, finished goods). Items with no cost are listed, not counted as ₹0.
5. **Low stock** = below the item's reorder level. **Machine use** = run hours logged ÷ (days × 24 h) per active machine. It needs start and end times on the floor entries.
6. **Material check** needs the month-end count; until then the gap is grey and provisional.
7. On **All plants**, the purchase registers and **Vendor on-time** ask you to pick a plant first.
8. If a card says **Couldn't load · Retry**, click **Retry**. The rest of the page stays usable.

### How to open a report and set its period
1. Pick the plant at the top bar (Owner and Admin can choose all plants).
2. Open **Reports > All reports** and click the report. Only the reports of your role are listed. The Owner starts on the Owner daily pack.
3. Choose the period in the **period picker**: **This month** (default), **Today**, **7 days**, **30 days**, **Last month**, **Quarter** or **Custom** (set **From** and **To**). The period goes into the address, so you can copy the link and the other person sees the same period.
4. Tap a figure, row or chart to see the rows behind it, and from there open the record.

### How to export or print
1. **Any report**: click **Excel** for the figures, or **Print**. On the phone the page stacks in one column.
2. **Owner daily pack**: **Export PDF** (two A4 pages) or **Open printable pack**. The emailed pack follows the same screen.
3. **Purchase registers**: the screen shows a preview; Excel, CSV and the prints hold the whole register.

### How to check how well the plan held (Planner, Plant Manager)
1. Open **Plan vs actual**, choose **30 days**.
2. Read **done in their slot** against 92%, and the **Needs a look** list first.
3. Tap a run to see the reason, for example the slot was more than 36 h old when the run was entered.

### How to see how each operator is doing (Plant Manager, Planner)
1. Open **Employee performance**. Choose the period.
2. Pick **Stage**, **Shift** or **Department** if needed.
3. Read **Reject %** and **Flagged QC** per operator. Tap a person to see the runs, and tap a job card to open it.
4. Click **CSV** (or **Excel**) to keep the figures.

### How to see why orders are cancelled or short-closed (Sales, Owner)
1. Open **Sales** and find **Cancelled / short-closed by reason**.
2. Set the dates, the kind and the customer.
3. Switch views to see it by customer or by month. **Pcs lost** shows what each reason cost.
4. Click a reason to open those orders in the Orders list.

### How to find customers at risk (Sales)
1. Open **Customer 360**. Customers marked **At risk** or **Watch** are shown in words.
2. Tap a customer to see month by month, open orders with stage, dispatches, sizes and quality.

### How to chase pending slitting cards (Store, RM issue)
1. Open **Slitting**. Cards still to write are first, with their age.
2. Click **Write pending slitting cards** and write each card on Reel & coil issue. Coils and wastage then fill in.

### How to get the Material check to show real figures (Store, Owner)
1. Enter the **month-end count** (Month-end close).
2. Write slitting cards for reels sent to the slitter, and fix recipes that name other paper (the reasons are listed on the report).
3. Each material then changes from **Count needed** to **Counted**.

### How to decide a QC hold from Quality
1. Open **Quality**. In the holds list, click **Decide** on the job card. The Plant head, Owner or Admin decides.
2. Click **All holds** to see the full list on Holds & inspections.

## Rules the system enforces
- **Reports are read-only** and follow the selected plant (automatic). A page opened without the right role shows "This page is not open to your role" (BLOCKS).
- **The period** is one picker, kept in the address (automatic). The compare is against the period before of the same length.
- **A figure that cannot be measured shows "Not measured" or "Count needed"**, never zero (automatic).
- **On time in full** = closed orders whose last dispatch date ≤ due date ÷ closed orders; the target shown is 95% (automatic). An order with no due date cannot be on time.
- **Plan vs actual**: **done in their slot** is shown against 92%; **As planned** needs the same day, shift and machine, and card times inside the shift when written (automatic).
- **Missed slot**: no floor entry for 36 hours after the slot; the card goes back to the planner's queue (automatic, never blocks the floor).
- **Customer 360 risk** over the last 3 months: At risk = 3 or more late orders, or 1 late with on time below 75%; Watch = 1 late order, or on time below 90% (automatic).
- **Stages keep their own unit** (bamboos at winding and oven, pcs at process and packing); kg and pcs are never added (automatic).
- **Slitting wastage %** counts only reels with a written card (automatic).
- **Quality first pass** counts only the first check of a batch or lot; record-only readings never fail (automatic); target 95%.
- **Machine use** = run hours ÷ (days × 24 h); without start and end times it is "Not measured" (automatic).
- **Material check** stays grey and provisional until the month-end count is entered (automatic).
- **Employee performance** reads the operator picked on each floor log; Reject % = rejected ÷ made. Only Owner, Admin, Plant Manager and Planner can open it (BLOCKS others).
- **Closures by reason**: pcs lost = the whole order qty for a cancel, the dropped balance for a short close (automatic).
- **Old addresses** open the page that took them over (automatic).

## Sample
**Monday review at Plant A, This month.**

| Report | Figure | What it means |
|---|---|---|
| Owner daily pack | Today: packed, dispatched, booked, stopped, late, each against yesterday | The first line to read on a morning |
| Owner daily pack | Booked ₹ ▲ 12% vs Oct | This month's booking is 12% above the same-length period before |
| Plan vs actual | Done in their slot 68.8% against 92% | Well under the target; open "Needs a look" |
| Slitting | 6 carded reels, 3,575 kg issued, 67.5 kg wastage | Wastage % = 67.5 ÷ 3,575 = 1.9% |
| Customer 360 | A customer with 1 late order and on time 80% | **Watch** (not At risk, because on time is not below 75%) |
| Material check | Kraft 180 GSM shows **Count needed** | Enter the month-end count; the gap is provisional until then |
| Employee performance | Suresh Patel, Process: 6,480 made, 130 rejected | Reject % = 130 ÷ 6,480 = 2.0% |

## Common questions
**Q: Where did Intelligence, Operations command, Throughput and the others go?** A: They were joined into the 15 reports. Old links still open the page that took them over (table in "The 15 reports").

**Q: Where is Inventory intelligence?** A: On **Stock overview**, in **Fast and slow movers**.

**Q: Why does machine use say "Not measured"?** A: Floor runs have no start and end times. Put start and end times on the floor entries; machine use then fills in.

**Q: Why is the Material check grey?** A: The month-end count is not entered yet, so each material shows **Count needed** and the gap is provisional. The reasons are listed (for example reels sent to the slitter with no slitting card).

**Q: Why does a figure say "Not reported" or "—"?** A: Your role cannot read that source, or it did not answer. Click **Retry**. It never shows a false zero.

**Q: Slitting coils and wastage say "Not recorded".** A: The slitting card for those reels is not written. Write it on Reel & coil issue.

**Q: Why is every customer "Watch"?** A: A customer with no on-time record yet falls below 90% on time, so it shows as Watch until orders close on time.

**Q: Why are so many runs "Run before planning"?** A: The floor logged the run before the planner gave the stage a slot. The floor is never blocked by this.

**Q: Why are winding and process figures in different units?** A: Each stage counts in its own unit; they are never added.

**Q: Which kg does the vendor on-time report count?** A: Only kg that QC accepted. Moved (one truck), closed-early, gate-made and not-yet-approved dated POs are in the notes below the table, not in the counts.

**Q: Transporter payable shows several LR numbers for one trip.** A: A hired truck that carried several challans has an LR no. and freight per challan; the report lists every LR. Excel keeps every column.

**Q: The transport cost per customer looks low for a customer who collects the goods.** A: A customer pickup is a trip at ₹0 by design.

**Q: Mileage is blank for a vehicle.** A: No fuel was entered for it in that month. Record the fills on Transport › Fuel.

**Q: Can I get the owner pack by email?** A: The system can send the owner pack every day (06:30 by default) through Background jobs; it follows the screen on two A4 pages. Ask the Admin whether it is switched on for your plant.

**Q: Quality's compare shows a moment late.** A: The compare with the period before is fetched separately.

## Related chapters
- Dashboard and Inbox
- Inventory and alerts (Stock overview, Fast and slow movers)
- Planner (winder, oven, process and slitting planning)
- Log output and Log QC
- Sales orders (close reasons)
- Masters (Employees, Reason codes)
- Holds & inspections and Customer complaints
- Reel & coil issue (slitting cards)
- Month-end close
- System and audit (Machines, Background jobs)

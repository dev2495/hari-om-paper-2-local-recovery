# Release note: open POs and purchase planner, Transport module, four quick fixes (29 Nov 2026)

Branch `feat/2026-11-29-po-transport`, built on the release live since 26 Nov (7788ca0). The additions are new tables and new pages. Existing POs, dispatches and live data are not migrated or changed. Plan: `Hari-Om-ERP-plan-PO-transport-29-Nov-2026.html`. Client-facing page: `Hari-Om-ERP-whats-new-29-Nov-2026.html`.

## R1: four quick fixes

### 1. Back-dated issue ("Issued on")
- **What changed:** both issue desks (Reel & coil issue, Material issue) have an **Issued on** date and **Shift A / Shift B** picker. It starts on the running shift, so live issuing needs no extra typing. One choice covers every reel or lot in the batch.
- **Rules:** a future date or shift, a closed month, and a date before the reel or lot came in or passed incoming QC are refused. Store can go back 3 days; the Plant Manager and Owner further. The server checks every rule again.
- **Records:** Issue history marks the row **Back-dated** with who typed it and when; the stock ledger moves on the chosen day; a slitting card inherits the shift. CSV gains Back-dated and Typed in (IST) columns.
- **Affects:** Store, RM issue, Plant Manager, Owner. **Do on go-live day:** nothing.

### 2. QC checks: "No rule for every line"
- **What changed:** a check with no rule for the whole material type now lists the lines with their own band ("COBB band set on 1 paper line — KRAFT-230-18BF (105–125 s)"), with **See all N** when there are more, and a **Set one rule for every line** button (Owner and Admin).
- Nothing was broken: the band was always used for its line. **Affects:** QC, Owner. **Do:** nothing.

### 3. Locked incoming QC decisions
- **What changed:** a saved Accept, Hold or Reject is read-only ("Accepted · usable · Yash, 28 Nov 18:00"). **Change decision** (QC, Plant Manager, Owner) needs a reason from the new list **Incoming QC decision change** (QD-…), can only move a reel to Hold or Reject, and is gone once the reel is issued. **Accept all weighed** only fills undecided rows. The server enforces the same, so a stale tab cannot override a decision.
- **Affects:** QC, Inward QC. Inward QC and Store cannot change a saved decision. **Do:** brief QC on the new link.

### 4. Full parchment colour on the job card and box labels
- **What changed:** the colour prints exactly as in the parchment master. The supplier is dropped only when the text after the last " / " matches a vendor in Masters › Parchment, no longer by cutting at the first slash. Same on the card back and the box label.
- **Open item:** the client's "job card -2.pdf" is still needed to confirm the exact card they expect.

## R2: open POs, purchase planner, dated POs

- **Open POs** (Purchasing › Open POs): vendor, grades, rates, total kg, valid till, terms and special instruction. A blank quantity or rate prints "–". The Owner's open PO is active at once; anyone else's goes to PO approvals. **Amend** (Owner/Admin) with a reason from the new list **Open PO amend / extra call-off** keeps a version; a new rate affects only later dated POs. **Short close** (plant head/Owner) stops new deliveries; **Cancel** only if nothing was called off. Print PDF in the client's format.
- **Purchase planner** (`/purchase/scheduler`, replaces the RM inward calendar as the start page): open POs left, a Week or Month calendar of deliveries centre, 30-day need per grade right. Book a delivery by clicking a day, pressing **Schedule** or dragging a red shortage onto a day. The Owner's booking is approved at once; others go to the Owner. Over-release warns; the Owner can go +10% with a reason; beyond that the open PO must be amended. Drag a chip (or **Move this delivery**) to move it: a PO revision with a reason from Supplier schedule change; re-send to the vendor.
- **RM inward calendar** (propose and approve) is unchanged at `/purchase/scheduler/calendar`. Old links with `?review=1` or `?view=` are sent there.
- **Dated PO numbers** continue the open PO's (OPO/17/03). Every PO prints in the client's format (letterhead, vendor, item lines with grade spec, numbered terms, special instruction).
- **No PO can be approved with a zero or blank rate**, whoever made it (before: only scheduled POs were checked).
- **Goods inward:** **Pull next delivery into this PO** (one truck, two deliveries; reason PV-ONE-TRUCK) and **Make dated PO from open PO** (unscheduled, dated today).
- **Vendor on-time deliveries** report (Purchasing › Purchase reports): per vendor and month, on time in full, late, short, still open, unscheduled.
- **System › Plants › Purchase order print:** open PO prefix, terms, letterhead tagline, email and phone.
- **Affects:** Owner, Store, Planner, Plant Manager, GRN.

## R3: Transport module

- **Masters › Transport:** vehicles (incl. CNG in kg, and the forklift), drivers (default incentive), transporters, fuel stations (with credit account). Customer master gets **Route km (one way)**.
- **Challan Transport section** (replaces typed vehicle, LR and transporter): Company vehicle, Transporter, 2/4-wheeler, Customer pickup. A company vehicle joins its open trip or starts a new one; a customer pickup is a closed ₹0 trip. If the link fails the seal stands and **Retry** appears. Sealing is never held.
- **Transport › Trips:** close with km and expenses. Closing km below opening is refused; over 1,500 km needs a tick; over 25% above twice the route km is flagged. Transporter trips record freight and bill no. Manual trips for pickup, return, service. Void only without challans. Only the plant head edits a closed trip, with a reason.
- **Driver pay** columns: Trips · km, Incentive, Helper pay, Food, Extra pay, Total, Advances, Net payable (Total minus advances); payments from the top button or the driver's month sheet.
- **Fuel** (with station account balance and payments), **Maintenance** (service, spare change with serials exactly as typed, breakdown with days off-road, expenses such as Fastag), tyre and battery register, bill photos in the Doc Vault, **Driver pay**.
- **Reports:** eight, with Excel: cost ₹/kg per customer, monthly cost per vehicle, mileage, km run, driver benefit, maintenance history, tyre life, transporter payable. Example: 275 km × ₹13.778/km = ₹3,789.06, plus ₹550 expenses = ₹4,339.06; over 2,000 kg that is ₹2.17/kg (a 1,200 kg customer → ₹2,603.44; an 800 kg customer → ₹1,735.62). The fuel rate is kept exact (₹58,158.60 ÷ 4,221 km) and the app rounds only at the end. 120 km on 12 L is 10 km/L.
- **Gate goods-out** shows the matching trip and never holds the truck.
- **Reminders** once a day: trip open over 24 h; vehicle documents or driver licence within 15 days; service due.
- **New roles:** **Transport** (lands on Trips) and **Accounts** (lands on Transport reports, read only).
- **Affects:** Dispatch (challan), Transport, Plant Manager, Owner, Accounts, Watchman (information only).

## Go-live day checklist
1. **Purchase print settings** (Owner/Admin): System › Plants › Purchase order print: open PO prefix, terms, letterhead tagline, email, phone.
2. **Roles:** give the Transport role to the transport clerk and the Accounts role to the people who read the cost reports (System › Users & access; they sign in again).
3. **Load vehicles, drivers and tyres** with `scripts/transport/seed_transport_golive.py` (preview first, then `--apply`) after the client confirms the flagged rows. The file has 12 vehicles, 7 drivers and 1 fuel station and 45 rows still marked "confirm" (for example GJ15AV0569 vs GJ15AX0569, 3657 vs 3567).
4. **Odometer:** record each vehicle's odometer reading on go-live day (vehicle page). The first trip opens from it.
5. **Route km** on the main customers (Masters › Customers).
6. Open the **Purchase planner** once as the Owner; raise the first open PO.
7. Check the help: in-app guide pages for the new screens and the handbook chapters Purchase planner (21), Transport and vehicles (33).

## Needed from the client
- Confirm the vehicle list and odometer readings and the 45 flagged rows in the go-live file.
- Send the drivers list and route km for the main customers.
- Send "job card -2.pdf".

## Help guide changes
Chapters updated: 00, 01, 06, 10, 14, 16, 20, 21 (now Purchase planner, RM inward calendar and expected arrivals), 23, 24, 27, 28, 29, 31, 32. New: 33 Transport and vehicles. In-app guides added for open POs, the planner, the RM inward calendar, vendor on-time, box labels, transport masters and transport reports; `validate-help-coverage.cjs` now passes including `/production/box-labels`.

## Polish after the first build
- Purchasing sidebar order: Purchase planner, Open POs, Purchase orders, Expected arrivals, then the rest. The planner's tabs are Purchase planner and RM inward calendar.
- Planner Week is a rolling 7 days from today (Previous 7 days / Next 7 days); Month opens on the current month.
- Dated PO badge reads "From open PO …"; amendments are numbered from 1.
- Vendor on-time: the current month is labelled "<Mon YYYY> so far".
- Vehicle form has tyre presets: Tempo / truck (6 + stepney), 4-wheeler / single rear (4 + stepney), forklift, 2-wheeler.
- People are shown by name everywhere (QC lock, open PO history, back-dated issue, trips, PO and debit note prints).

## Review fixes (after independent review)
**Purchase**
- Dated PO edit: vendor, GSTIN and address locked; only the open PO's grades, at its rate; terms and contact are the open PO's. A new delivery date moves the planner chip and the print.
- Pull next delivery: the later dated PO reads "Moved into <PO> (one truck)", not Short closed, and never counts against the vendor.
- An Owner booking at a rate other than the open PO's asks "Why a rate other than the open PO's"; the reason is saved on the PO and in the open PO history.
- Past the valid-till date, booking or moving still works with a warning and a flag; the Owner extends via Amend.
- Rates take at most 2 decimals, kg at most 3.
- Planner "Cheapest open PO" lists only open POs with kg left and shows the kg left; no rate says "rate not agreed yet".
- Vendor on-time: only QC-accepted kg count; new Not delivered column; moved, closed-early, gate-made and not-yet-approved dated POs are in the notes.
- Open PO history reads as sentences; automatic revisions print "Automatic revision: delivery moved by <name> …, approved as part of the open PO"; normal POs print "Expected: <date>" or "As agreed".
- All plants: the open PO register is read-only across plants; any spelling of RP-PM/OT is refused as a prefix.

**Issue and QC**
- Change decision only moves a lot to Hold or Reject; a held lot can go to Reject; only QC or the Owner can undo a rejection. Conceded, returned and issued lots show why they cannot change.
- A held lot is released by a re-test on the bill sheet (Re-test box; "Close the earlier hold if it passes"). Out of band it stays held and can go for a concession.
- A back-dated issue typed into a counted month shows under "changed after the count" on the month-end figures and still counts on the chosen day.
- Issue history and ledger lists: Shift A before Shift B within a day, then typed order.

**Transport**
- Challan: a vehicle not in the master can be typed (Use number), and the driver (Use name); Transport links it later. "Start a new trip instead" takes the closing km of the open trip.
- Trips desk panels: Unlinked challans, Expenses to add, Gate: out with no open trip (one notification per vehicle per day).
- One open trip per vehicle; km below the last reading or overlapping another trip is refused, a gap is allowed. Hired truck with several challans: LR no. and freight per challan; transporter payable lists every LR.
- Maintenance: odometer below the last reading is saved and flagged "Below last reading"; a spare change before the tyre already fitted is refused; forklift tyres show days fitted. Impossible figures and dates are refused.
- Expired papers are reminded weekly after expiry (daily before).
- Closed trips, vehicles and monthly vehicle cost fit a laptop screen; Excel keeps every column.

## Last fix round
- QC: a lot held through Change decision (or a first-time Hold by choice) is released only by QC or the Owner, after a re-test with a reading for every measured check; Inward QC sees it read-only. Out-of-band holds keep the old rule. The bill list shows searched bills first, then the newest.
- Purchase: a dated PO moved by Pull next delivery reads "Moved into <PO>" with no amount everywhere (lists, detail, approvals, PO-lines register and exports with a moved quantity column). An open PO rate of ₹0 is refused; an open PO without a rate is never named cheapest. P, A and IN cannot be the open PO prefix. A switched-off vendor cannot get new deliveries. A dated PO revision refuses more than 2 decimals.
- Transport: "Start a new trip instead" with the same km as the open trip is refused; closing a trip with a challan at 0 km needs the tick "The vehicle did not move"; tyre km run uses the highest valid reading from trips, fuel or service.
- Stock ledger: a same-day issue sorts after its inward, so the running balance never dips negative.

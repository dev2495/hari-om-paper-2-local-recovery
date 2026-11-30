# Release note: vendor materials, GRN print, job card, visitor approval, sidebar, real numbers and stock overview (30 Nov 2026)

Branch `feat/2026-11-30-round`, built on the release live since 29 Nov (946c740). It merges five streams: purchase and stores (A), job card (B), visitors (C), sidebar (D) and real numbers with the new Stock overview (E). Plan: `Hari-Om-ERP-plan-vendors-jobcard-visitors-sidebar-29-Nov-2026.html` (all 14 decisions taken at their defaults). Client-facing page: `Hari-Om-ERP-whats-new-30-Nov-2026.html`.

## A: Purchase and stores
- **Vendor materials:** Masters › Vendors › a vendor › **Materials this vendor supplies** (type chips, search, **Link**, **Add a whole grade**, last rate, vendor's own name for it). **+ New vendor** also ticks materials.
- **PO, open PO and Receive goods (no PO)** list only the vendor's materials. **Show all materials** and the prompt **Link and use** / **Use once** let anyone allowed pick another. If the vendor is changed, unsupplied lines turn amber ("Not supplied by …") and are kept. A vendor with no links shows everything with an amber hint. Under the rate: "Last: ₹46.50/kg on 12 Nov · GRN P/26/011".
- **GRN print:** **Print ▾** on a GRN register row and on the GRN: **GRN with reels**, **GRN + reel labels**, **Reel labels only**. Tick rows and use **Print selected** (one GRN per page). **Print history** on the GRN.
- **Reel label:** VARIETY is the material code; GSM is the grade number or blank.
- **Oven batch time (hours)** (was "Cycle hours per batch") on System › Machines, with the working, an amber warning and the 30-day average from the oven log.
- **Affects:** Owner, Admin, Store, Planner, Plant Manager, GRN.

## B: Job card
- **Why the back showed 0.00 g:** the old back worked weights out in the browser from today's active papers of the current plant. A paper that was switched off, replaced at go-live or in another plant (after the 3 Nov split) had GSM 0, so every weight was 0 g, while the front used the weights frozen at release. The new back reads the frozen figures. Specifications › Print falls back to the recipe's saved GSM. Not yet confirmed on live data.
- **New front:** Date, Customer, Denier, Vendor (parchment maker of the colour), Mandrel, Lot no. / Size, Weight, C.S, Colour, Qty, No. of bamboos; blank reading cells; empty Combination box.
- **New back:** size, paper with weights, wet and dry ID / OD with moisture, moisture loss and wet weight, adhesive, parchment, notch and packing, drawing, dispatch table, footer with spec no., version, dates, status. Unknown values print blank, never 0.00.
- **Settings › Job card layout** (Owner and Admin, one plant; All plants is read only): 12 header boxes, rows per stage, ranges print or blank, combination box, dispatch place, back blocks, language, live preview, **Preview PDF**, **Save as vN**, **Reset to standard** (Client design Nov 2026 or Previous standard Oct 2026), **Versions**. Always one A4 sheet.
- **Known gaps:** output rows are not on the layout page; wet CS prints the winder's pre-dry CS.

## C: Visitors
- The **host approves first**. Buttons: Approve send in, Approve I'll come to the gate, Wait 10 / 20 / 30, Decline with a reason. A department's first answer wins. **Let in** works only after approval (plant head can override with a reason). Delivery visits need no approval.
- **Reminders:** 3 minutes (host and department), 6 minutes (plant head). Colleagues of a named host may answer after the 3-minute reminder.
- Gate desk: **Call host**, **Approved on phone**, escort choice (Guard takes to office, Host collects at gate, Goes alone for visitors with 3 or more earlier visits), **Expected today**. Check-in has a safety tick (English and Hindi).
- **My visitors** for every user except Watchman-only; **+ Invite a visitor** with **Share on WhatsApp**; invite pass works once, in its day and window; host gets "Your visitor has arrived". The pass stops at Out.
- **Phone alerts** (web push) with **Allow phone alerts**; the bell checks every 7 seconds with a chime and pop-up. System › Users has a **Mobile** field; System › Plants › Gate has the visitor rules.
- **Known limits:** iPhone browsers cannot scan the gate QR (use an Android phone at the gate); phone alerts on iPhone need Add to Home Screen (iOS 16.4 or later); the safety tick is checked on screen only.
- **Affects:** every user, Watchman, plant head, Owner, Admin.

## D: Sidebar
- 8 workspaces plus Settings and Guide; workspace home pages; **My shortcuts** (star, saved to the login); **All reports**; **Ctrl K** also finds orders, job cards, AIT reels, GRNs, vendors and customers; red dot on a workspace with waiting items; **?** opens the handbook chapter.
- Small pages became tabs: Job card manager (Manage tab), Fuel / Maintenance / Driver pay (Vehicle costs), Invoice differences and Debit notes (Bills & claims), Material standards / Stage rules / Production season (QC rules), Stock alerts and Reorder rules (Stock). Page addresses and access did not change, except that Dispatch no longer sees "Order close reasons" (the page already refused Dispatch).

## E: Real numbers and Stock overview
- **ⓘ** on every figure, **Couldn't load · Retry** instead of a false 0, a **Missing data** line, period figures vs right-now figures.
- Stock value in ₹ split by type, with the no-cost list; low stock = below reorder level; machine use = run hours ÷ (days × 24 h) per active machine; **Variance** from the month-end close (actual blank until entered); loss reports skip shifts with no reconciliation; purchase registers and Vendor on-time ask for a plant on All plants.
- **Stores › Stock:** tiles, paper by grade with days of cover, needs attention, in and out, health, age in kg and ₹, other materials, racks, movements; one row per plant on All plants.
- **Known gaps:** machine use shows 0 % until floor entries have start and end times; the flagged-entries list is still capped at 200; the variance report's "within limit" reading needs a second look (actual use is blank until the month-end close is entered). The production and sales analytics feeds are limited to the roles that open reports built from them (Operator, Watchman, GRN, Material issue, Transport and Accounts get "Not available for your role").

## Release steps
1. Deploy the branch as usual. No new environment variables are needed (the phone alert keys are generated and stored by the app; `WEB_PUSH_*` are optional).
2. New Python dependency **pywebpush==1.14.1** (already in `requirements.all.txt` and the auth requirements): rebuild the images.
3. Database changes are created at start-up or by the migrations that ship with the services: vendor materials and GRN print log (inventory migration 020), job card layout versions (production migration 013), visitor columns (inventory migration 021), phone alert tables and users' mobile (auth). No existing record is changed.
4. **Run once, after deploy, as the Owner** (idempotent, prints the count per vendor):
   `ERP_OWNER_EMAIL=… ERP_OWNER_PASSWORD=… python scripts/release/seed_vendor_materials_2026_11_30.py --bff <url>`
   Without it, vendors start unlinked (full list and an amber hint). Check the counts with the client.
5. Check Settings › Job card layout once and print one card and one Specifications print to confirm the 0.00 g fix on real specs.

## Go-live to-dos for the client
- Add a **mobile number** for every user who can be a host (System › Users).
- Put an **Android phone** at each gate for scanning passes.
- Each host taps **Allow phone alerts** on their own phone (iPhone: Add to Home Screen first).
- Owner reads the **safety rules text** and the **visit purposes** in System › Plants › Gate.
- Check each vendor's linked materials after the first seed.
- Send the real paper weights of OD112P5-L2200 V1, the wet and dry moisture bands (or confirm the spec's final moisture), and confirm the hand-drawn back is read correctly.
- Open the new Stock and reports pages once and tell us any figure that looks wrong.

## Known limits
- The GRN PDF writes "Rs." (the font has no rupee sign); the challan date prints "–".
- "GRN + reel labels" uses A4 sheets of 8 and covers reels only.
- Oven average assumes a 12-hour shift.
- Vendors' material lists are filled from history at release; a vendor with no history starts empty.
- Machine use needs start and end times on floor entries.

## Help guide changes
Chapters updated: 01 (workspaces, search), 03 (phone alerts), 10 (new card), 20 (vendor materials), 23 (GRN print, reel label), 26 (Stock overview), 27 (numbers), 28 (vendor materials), 29 (oven batch time, job card layout, visitor rules, mobile), 31 (visitor approval, My visitors, invites). The PDF and HTML pack are not rebuilt in this change.

## Reports redo (second release of 30 Nov)

### What changed
- **One period picker** on every report (This month default; Today, 7 days, 30 days, Last month, Quarter, Custom), kept in the address. Figures are tagged **Now** or the period, with a compare such as "▲ 12% vs Oct" against the period before of the same length.
- Grey **Not measured** / **Count needed** with where to fix it; **ⓘ** on every figure; tap a figure or row to see the rows behind it; Excel and print on every report; phone layout; motion off when the device asks for reduced motion.
- **Owner daily pack** opens first after the owner signs in: today in one line (packed, dispatched, booked, stopped, late; vs yesterday), then the period in three groups (orders and money; the floor; quality and stock), every earlier figure kept, a "Needs your decision" list with who acts, machine use "Not measured" until floor runs have start and end times, Plants side by side on All plants. PDF and emailed pack follow the screen on two A4 pages.
- **Sales** (booked and dispatched ₹ and pcs, on time in full vs 95%, late orders oldest first, lead time split), **Customer 360** (last 3 months, risk in words, tap a customer), **Dispatch** (per day/week, challans, waiting at the gate), **Production** (tabs Output, Machines, Operators, Stopped, Entry delay; one chart per stage in its own unit with the plan line), **Plan vs actual** (done in slot vs 92%, "needs a look" first), **Employee performance** (bamboos never added), **Material check** (Counted / Count needed; grey provisional gap until the month-end count), **Quality** (first pass per check point vs 95%), **Suppliers & paper** (per mill), **Purchase registers** (preview; Excel/CSV/prints hold the whole register; All plants asks for a plant), **Slitting** (cards to write first; coils and wastage "Not recorded" until written), **Exceptions** (one page).
- **Stock overview** gains **Fast and slow movers**; Inventory intelligence is retired into it.
- **Affects:** Owner, Admin, plant head, Plant Manager, Planner, Sales, Store, QC, Dispatch.

### The 23 → 15 report map
| Old address / report | Opens now |
|---|---|
| Intelligence (/analytics), operating dashboard, Plants | Owner daily pack (Owner, Admin, plant head); All reports for other roles |
| Throughput, Operations command | Production |
| Planning performance | Plan vs actual |
| Sales analytics / Sales pulse | Sales |
| The two Exceptions pages | Exceptions (one page) |
| Inventory intelligence | Stock overview, Fast and slow movers |
| Supplier & reels, Loss | Suppliers & paper |
| Variance | Material check |
| Owner daily pack, Customer 360, Employee performance, Tooling, Quality, Purchase registers, Stock overview, Slitting, Dispatch, Transport reports, Plan vs actual, Production, Sales | Same name, redone |

The 15: Owner daily pack, Sales, Customer 360, Production, Plan vs actual, Employee performance, Tooling, Material check, Quality, Suppliers & paper, Purchase registers, Stock overview, Slitting, Dispatch, Transport reports. Saved shortcuts and old links keep working.

### Server additions
- New report endpoints and the period/compare handling are on the server only. **No schema change**; no migration to run.

### Image change
- The image now installs **fonts-dejavu-core** so the **₹** sign prints in PDFs (the owner pack PDF and emailed pack). The release script builds the image from the commit, so this happens on its own.

### Known limits
- **Machine use** needs start and end times on floor entries; until then it reads "Not measured".
- **Material check** needs the month-end count; until then the gap is grey and provisional.
- **Quality's compare** with the period before is fetched separately and can appear a moment after the figures.

### Go-live to-dos for the client (reports)
- Enter the November month-end count; put start and end times on floor entries; write slitting cards for reels sent to the slitter; set reorder levels.

### Help guide changes
Chapters updated: 01 (Owner start page, 15 reports), 26 (Fast and slow movers), 27 (rewritten for the 15 reports). The PDF and HTML pack are not rebuilt in this change.

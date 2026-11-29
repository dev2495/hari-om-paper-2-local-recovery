HARI OM TUBEOS HELP GUIDE - Chapter 33: Transport and vehicles
Section: Gate, documents and transport. Accurate as of 8 November 2026. Hari Om TubeOS is the ERP for a paper tube plant (sales orders, planning, shop floor, quality, purchasing, stores, reports).
Screenshots named in this file are in the visual handbook (Hari-Om-TubeOS-Help-Guide.html or .pdf), chapter 33.

# Transport and vehicles

> **What it is:** the module that records how every challan leaves the plant (company vehicle, transporter, 2/4-wheeler or customer pickup), the trips with their km and expenses, fuel, maintenance and tyres, driver pay, and the reports that turn them into cost per kg, cost per vehicle and mileage.
> **Who uses it:** the new **Transport** role (lands on Trips) runs the module. Dispatch fills the challan's Transport section and may close trips. The Plant Manager (plant head) does everything and alone edits a closed trip. **Accounts** (new, read only) reads the reports. Owner and Admin can do everything. Store and the Watchman only read the vehicle and driver pickers.
> **Where:** Sidebar > Transport > Trips (/transport/trips), Fuel (/transport/fuel), Maintenance (/transport/maintenance), Driver pay (/transport/driver-pay), Reports (/transport/reports), Vehicles & drivers (/masters/transport, the vehicle page is /masters/transport/vehicles/...). The challan section is on Dispatch > Make challan (/logistics/dispatch/new).

## At a glance
- **One challan, one trip.** When a challan is sealed on a company vehicle it joins that vehicle's open trip (or starts one). A vehicle has at most one open trip, so a run with two customers is one trip with two challans.
- **Close the trip when the vehicle is back.** Type the closing km and the expenses. The opening km comes from the vehicle's last closing km, so the odometer chain has no gaps. Anything missing shows as **unlogged km**.
- **Cost per kg comes from the trip.** A company trip costs actual km x the vehicle's fuel rate per km for that month, plus the trip expenses. A transporter trip costs the freight. A customer pickup costs ₹0. The cost is shared over the trip's challans by kg.
- **Nothing here ever holds a truck.** Sealing, gate goods-out and dispatch never wait for transport. A failed trip link is retried; a mismatch at the gate is only a note.
- **Fuel is a log, not a trip field.** Fuel is bought at fills (litres of diesel or petrol, kg of CNG). Mileage and the fuel rate per km are worked out from the fills, so nobody retypes a rate on each trip.
- **Vehicle papers are watched.** Insurance, PUC, fitness, permit, road tax, RC and a driver's licence send a reminder 15 days before they expire.

## The flow

Flow diagram: Challan to cost per kg
Steps: 1. Make challan (done by Dispatch) -> 2. Pick how goods leave - company vehicle, transporter, 2/4-wheeler, pickup -> 3. Seal (done by Dispatch) - joins the vehicle's open trip -> 4. Truck goes (done by Watchman) - trip shown, never held -> 5. Close trip with km and expenses (done by Transport) -> 6. Reports (done by Plant Manager/Accounts)
If it goes wrong after 'Seal': 1. Link fails -> 2. Transport not linked -> 3. Retry (done by Dispatch)
If it goes wrong after 'Close trip with km and expenses': 1. Over 1,500 km -> 2. Tick to confirm -> 3. Close trip



Flow diagram: Fuel, service and tyres
Steps: 1. Fill at the pump (done by Driver) -> 2. Record fill (done by Transport) - qty, rate, station, odometer -> 3. Mileage and fuel rate per km
Steps: 1. Breakdown or service (done by Driver) -> 2. Record maintenance (done by Transport) - spares with serials -> 3. Tyre register updated -> 4. Maintenance history and vehicle cost



Flow diagram: Setting up (once)
Steps: 1. Add vehicles, drivers, transporters, fuel stations (done by Plant Manager/Transport) -> 2. Type each vehicle's odometer reading -> 3. Load tyres by position -> 4. Fill route km on the main customers (done by Admin/Owner)


A trip is the unit of cost. Everything else (fuel, maintenance, other costs) is attached to the vehicle and spread over its km for the month.

## Screen tour

### Trips (/transport/trips)
[Screenshot "transport-trips": Transport Trips page with four tiles, filters and an open trip with its close form]
*Figure: Trips. At the top the page says "A challan sealed on a company vehicle joins its open trip. When the vehicle is back, type the closing km and the expenses to close the trip." Four tiles: Open (vehicles out), Awaiting km (back, closing km to type), Over 24 h (open more than a day, in red) and Closed this month. Filters: search "Trip no., vehicle, driver, customer, challan", From and To dates, All vehicles, Any mode, Any purpose. A **New trip** button makes a trip without a challan. Below, the trip table.*

[Screenshot "m-transport-trips": Trips on a phone]
*Figure: Trips on a 390 px phone: the same tiles and the trip cards stacked.*

What you see:

1. **Tiles**: click one to filter the list. **Awaiting km** is the working queue.
2. **Filters**: **Status** (Open trips or Closed trips), **Vehicle**, **Mode** (Company vehicle, Transporter, 2/4-wheeler, Customer pickup), **Purpose** (Delivery, Pickup, Return, Service, Other) and the dates.
3. **Table**: trip number (for example TR/26/0412), vehicle, driver or transporter, the customers and kg on it, chips for flags (Awaiting km, Previous day open, Km over route, Opening gap), and an **Open it** link. A trip with no challan says **No challan**.

The **trip page** shows **Challans on this trip**, the opening and closing km, **Actual km** and the route km, the expenses, the cost and its history. Open trips have the close form; closed trips show **Edit trip** for the plant head.

The **close form** has: **Opening km** (from the last closing km), **Closing km**, **Actual km** (worked out), **Toll / Fastag**, **Unloading**, **Lunch / dinner**, **Misc**, **Driver incentive** (starts at the driver's usual amount), **Helper pay**, helpers, notes and the button **Close trip**. A transporter trip shows **Freight** (per LR when it carried several challans) and **Transporter's bill no.** instead, and km is optional. On a laptop some columns of the trip, vehicle and monthly cost tables sit on a second line; **Download Excel** keeps every column.

### Challan Transport section
[Screenshot "dispatch-challan-transport": The Transport section of a delivery challan with a company vehicle picked]
*Figure: the Transport section of the challan. A heading "How the goods leave" with four choices: Company vehicle, Transporter, 2/4-wheeler, Customer pickup. For Company vehicle: Vehicle (search the vehicle number), Driver, Driver phone, Helpers, and a line "Joins open trip TR/26/0412 · left 09:40 · carries SO/26/11/12 Dodhia (800 kg) · opening km 67,971" with Start a new trip instead.*

See the Dispatch chapter, **How to fill the Transport section of the challan**.

### Fuel (/transport/fuel)
[Screenshot "transport-fuel": Transport Fuel page]
*Figure: Fuel. Header text "Every fill: vehicle, quantity (L or kg, as the vehicle's fuel), rate, station, bill no. and the odometer. Mileage and ₹/km in the reports come from here." A **Record a fill** form (Date, Vehicle, Quantity, Rate, Amount "Qty x rate; type to change", Station, Bill no., Odometer "Recommended", Paid by Cash / Station account / Other), the list of fills with Edit and Void, **Totals per vehicle**, and a **Station ledger** with **Record payment** and the running balance "We owe".*

### Maintenance (/transport/maintenance)
[Screenshot "transport-maintenance": Transport Maintenance page]
*Figure: Maintenance. A form **Record maintenance or a vehicle cost**: Date, Vehicle, Driver, **Maintenance type** (Regular service, Spare change, Breakdown, Other, or an expense such as Fastag), Garage / dealer, Bill no., Odometer, Description ("What failed and what was done"), Total ₹, **Days off-road** (for a breakdown), **Add spare** rows (Spare type Tyre / Battery / Other, Position, Serial no., Make / dealer, Qty, Rate, Serial removed), and **Add bill photo (optional)**. Below, the **Maintenance history** with filters and Void entry.*

### Driver pay (/transport/driver-pay)
[Screenshot "transport-driver-pay": Driver pay for a month with Net payable pinned at the right]
*Figure: Driver pay for a month. One row per driver: Trips · km, Incentive, Helper pay, Food, **Extra pay** (allowance, fixed pay and other in one column; hover or open the driver's month sheet for the split), Total, Advances and **Net payable** (pinned at the right). A hint line reads "Total = incentive + helper pay + food + allowance + fixed pay + other; advances are taken off in Net payable." (In the screenshot the month has only allowances, so that column is named Allowance instead of Extra pay.) Click a driver to open his month sheet with his trips and payments. The top **Record payment** button opens "Record a driver payment" (Driver, Date, Payment kind, Amount, Note).*

[Screenshot "m-masters-transport-vehicles": Vehicles list on a phone]
*Figure: Masters › Transport on a phone: the vehicle list as cards.*

[Screenshot "m-transport-fuel": Fuel on a phone]
*Figure: Fuel on a phone.*

### Reports (/transport/reports)
[Screenshot "transport-reports": Transport Reports page]
*Figure: Transport reports with the list of eight reports, the period and vehicle filters and Download Excel.*

Eight reports, each with **Download Excel** (see the Reports chapter for the list). Filters: period, vehicle and, on the customer report, **Cost basis** (Running cost or Full cost). A box **Read with these notes** explains caveats.

### Vehicles & drivers (Masters › Transport, /masters/transport)
[Screenshot "masters-transport-vehicles": Masters Transport, Vehicles tab]
*Figure: four tabs: Vehicles, Drivers, Transporters, Fuel stations. The vehicle list shows number, make and size, fuel, last odometer, next service and whether the vehicle is active. A vehicle page shows the documents with expiry, **Tyres and battery** (what is fitted where, since when, km run), maintenance history, last trips, mileage and km this month, and **Scans of the papers** (kept in the Doc Vault).*

[Screenshot "masters-transport-vehicle-form": Add vehicle form with tyre presets]
*Figure: the Add vehicle form: Vehicle no., Type, Make, Model, Body size, Capacity, Fuel, Default driver, Odometer at go-live with its reading date, Service every km or months, and Tyre positions with the presets Tempo / truck (6 + stepney), 4-wheeler / single rear (4 + stepney), Forklift (4) and 2-wheeler.*

[Screenshot "masters-transport-vehicle-detail": A vehicle page with documents, tyres and battery]
*Figure: a vehicle page: tiles Last odometer, Open trip, Km this month, Mileage this month and Next service; Documents with days left; Scans of the papers; and Tyres and battery drawn by position with serial, make, fitted date and km run.*

## Step by step

### How to add a vehicle
Roles: Plant Manager, Transport, Owner, Admin.

1. Open **Masters › Transport**, tab **Vehicles**, click **Add vehicle**.
2. Type the **Vehicle no.** (for example GJ-15AV-7527; it is saved normalised, with dashes, and must be unique in the plant). Pick the **vehicle type**: Tempo, Truck, 2-wheeler, 4-wheeler, Forklift or Other. A forklift gets fuel and maintenance only, no trips.
3. Fill make, model, body size (for example 17 ft) and capacity in kg. Pick the **fuel**: Diesel (L), CNG (kg), Petrol (L) or Electric.
4. Pick the **Default driver**. It fills in on the challan when this vehicle is picked.
5. Type **Odometer at go-live** with the **Reading date**. The first trip opens from this reading.
6. Set **Service every** (km, months or both) so reminders can work. Under **Tyre positions** pick a preset: **Tempo / truck (6 + stepney)**, **4-wheeler / single rear (4 + stepney)**, forklift or 2-wheeler, then adjust with **Add a tyre position** if needed.
7. Add the **documents** with number and valid-till date: insurance, PUC, fitness, permit, road tax, RC (each once).
8. Click **Save vehicle**. The message says "Saved as GJ-15AV-7527".

### How to add a driver, a transporter or a fuel station
1. **Drivers** tab, **Add driver**: name, phone (10 digits), licence no., **Licence valid till**, employee code, **Default incentive per trip** (filled in when this driver's trip is closed). **Save driver**.
2. **Transporters** tab, **Add transporter**: name, phone, GSTIN (15 characters), contact person, **Usual rate** (for information, for example ₹2,500 per trip to Surat). Transporters are kept apart from purchase vendors. They can also be added on the challan.
3. **Fuel stations** tab, **Add fuel station**: name, and tick **Credit account** if the plant buys on credit there (for example Tanu Motors CNG), with the **Opening balance (we owe)**. Its balance then shows on Transport › Fuel.

### How to load the tyres of a vehicle (go-live)
1. Open the vehicle page. In **Tyres and battery** click **Load go-live tyres**.
2. For each position type the serial no. (kept exactly as typed), make, fitted-on date and rate. Save.
3. This works only while the vehicle has no tyre history. After that, tyres change through a spare change on **Maintenance**.

### How to link a challan that has no trip (Trips desk panels)
Roles: Transport, Dispatch, Plant Manager (Owner and Admin too).
The Trips page shows three panels only when they have something in them.

1. **Unlinked challans**: "Sealed and gone, but not on a trip yet. Link each one so its kg and cost count." For each challan pick **Link to a vehicle** (search the vehicle, or **Add vehicle** if it is "Vehicle not in the master"), then join the vehicle's open trip, or close it with its closing km and **Start a new trip**, or press **Retry**. A challan sealed with a typed vehicle number waits here until the vehicle is in the master.
2. **Expenses to add**: trips that a challan closed ("Start a new trip") with their closing km. Add toll, unloading, food and incentive once; no reason is needed ("Expenses saved.").
3. **Gate: out with no open trip**: a truck went out at the gate with no open trip. "The truck was not held. If it carried our goods, link its challan or open its trip; the note clears once the vehicle has a trip that day." Transport and the plant head get one notification per vehicle per day.

### How to close a trip
Roles: Transport, Dispatch, Plant Manager, Owner, Admin.

1. Open **Transport › Trips**. Click the **Awaiting km** tile, then **Open it** on the trip.
2. Check the challans on it. Check **Opening km** and type **Closing km**. **Actual km** is worked out.
3. Click **Add km or expenses (optional)** if hidden, and fill **Toll / Fastag**, **Unloading**, **Lunch / dinner**, **Misc**, **Driver incentive**, **Helper pay**.
4. For a transporter's trip type the freight (₹0 or more) and **Transporter's bill no.**; km is optional. If a hired truck carried several challans, the form shows **Freight per LR**: type each challan's LR no. and freight. Transporter payable lists every LR.
5. If the actual km is more than 1,500 a message asks you to tick the box if that is right. If it is more than 25% over the route you see a warning; the trip is flagged and can still be closed.
6. Click **Close trip**. The trip shows its cost and ₹/kg.

### How to make a trip without a challan
1. On **Trips** click **New trip** ("New trip without a challan").
2. Pick the **purpose**: Pickup, Return, Service or Other (Delivery is for challans). Pick the vehicle kind, vehicle and driver (or, for a transporter, type the vehicle number and driver's name), the trip date and helpers.
3. Save, then close it with km and expenses like any trip. Its cost stays on the vehicle and is not charged to any customer. This keeps the odometer chain whole for service runs and collections.

### How to void or correct a trip
1. A trip with no challan can be voided: open it and use **Void** with a reason. It stays in the list as Void. A trip with challans cannot be voided.
2. A closed trip is changed only by the plant head: on the trip click **Edit trip**, change the km or expenses and write **Reason for the change**. The reason stays in the trip history. The cost and reports change with it.

### How to record a fuel fill
Roles: Transport, Plant Manager (Owner and Admin too).

1. Open **Transport › Fuel**, **Record a fill**.
2. Pick the date and vehicle. Type the quantity in the vehicle's unit (L or kg) and the rate. **Amount** fills as quantity x rate; type over it only if the bill says otherwise.
3. Pick the **Station**, type the **Bill no.** and the **Odometer** (recommended; it feeds the mileage check).
4. **Paid by**: **Cash**, **Station account** (only for a station that keeps an account) or **Other**. Save ("Fill saved").
5. To correct a fill, edit it or **Void** it ("Void this fill?"). To pay a station account use **Record payment** in the **Station ledger** (date, amount, **Ref (cheque / UTR)**, note). Fills on account add to what we owe; payments reduce it.

### How to record maintenance, spares and other costs
Roles: Transport, Plant Manager (Owner and Admin too).

1. Open **Transport › Maintenance**, **Record maintenance or a vehicle cost**.
2. Pick the date, vehicle, driver and the type: **Regular service**, **Spare change**, **Breakdown**, **Other**, or an expense (Fastag recharge, insurance premium, road tax, permit, PUC, fine, washing).
3. Type the garage, bill no., odometer and a description. Type the **total ₹** (2 decimals). For a breakdown type the **Days off-road**.
4. For a **Spare change** click **Add spare** for each part: type (Tyre, Battery, Other), the **position** (for a tyre; two tyres cannot be on the same position), **Serial no.** (kept exactly as typed, so 00B17 stays 00B17), make or dealer, quantity, rate and **Serial removed**. At least one spare is needed.
5. Optionally add a bill photo; it is kept in the Doc Vault against this entry.
6. Save. A tyre with a position closes the old tyre at that position and records its km run (odometer now minus odometer when fitted). The tyre register on the vehicle page updates.
7. A wrong entry is voided ("Void this entry?"): it stays in the history as Void and leaves the vehicle cost.

### How to record a driver payment and read driver pay
1. Open **Transport › Driver pay** and pick the month. One row per driver shows trips, km, incentive, helper pay and food from closed trips, plus the payments entered here.
2. Click the top **Record payment** button (or **Record payment** in the driver's month sheet; there is no button on each row): driver, date, **Payment kind** (Advance, Allowance, Fixed pay, Other), amount and note. Void a wrong one with **Void payment**.
3. Read **Total** (incentive + helper pay + food + allowance + fixed pay + other) and **Net payable** (Total minus **Advances**). **Extra pay** groups allowance, fixed pay and other; hover it or open the driver's sheet for the split. Salary is not included unless entered as fixed pay.

### How to read the transport reports
1. Open **Transport › Reports**, pick the report, the period and, if needed, the vehicle.
2. Read **Read with these notes** first. Click **Download Excel** to keep it.
3. The Reports chapter lists what each report answers and how it is worked out.

### How to see who is out (gate)
At gate goods-out the watchman types the vehicle number and the screen shows the vehicle's open trip and challans, or an amber "No open trip for this vehicle". It never stops the truck. See the Gate desk chapter.

## Rules the system enforces
- **BLOCKS:** closing a trip that carries a challan at 0 km (closing km equal to opening km) needs the tick **"The vehicle did not move"**. On the challan, **Start a new trip instead** with the same km as the open trip is refused: "Type the km the vehicle shows now; TR/.. started at N km".
- **Tyre km run** uses the highest valid reading from trips, fuel or service, so a tyre fitted at a service shows km before any trip.
- **ONE OPEN TRIP PER VEHICLE:** **New trip** says so if the vehicle already has an open trip ("Has open trip TR/26/0412. A vehicle has one open trip at a time."). A trip whose km are below the vehicle's last reading, or overlap another trip's km, is refused with the reason. A gap is allowed (it shows as unlogged km).
- **BLOCKS:** impossible figures and dates: very large amounts, a date more than 1 day ahead or more than about 2 years back are refused with a plain message.
- **Maintenance:** an odometer below the vehicle's last reading is saved and flagged **Below last reading**; next service ignores it. A spare change dated before the tyre already fitted at that position is refused. Forklift tyres show **days fitted** (a forklift has no trips).
- **Reminders:** a document or licence that has expired is reminded **weekly** (daily before it expires).
- **BLOCKS:** closing km below the opening km ("Closing km (68,100) is less than opening km (68,246). Check the odometer.").
- **BLOCKS (until ticked):** a trip over 1,500 km needs the confirmation tick.
- **FLAGS:** a trip more than 25% over its route km (twice the customer's route km, the largest of the customers on the trip) gets the flag **Km over route**. It is never refused.
- **BLOCKS:** a transporter trip needs the freight amount (₹0 or more); km is optional. A customer pickup closes at once at ₹0.
- **BLOCKS:** a trip with challans cannot be voided. A closed trip is edited only by the plant head with a reason.
- **BLOCKS:** a fuel fill needs a quantity and a rate above 0. **Station account** needs a station that keeps an account. **WARNS:** an odometer lower than the vehicle's previous fuel reading is flagged, not refused.
- **BLOCKS:** a spare change needs at least one spare with its type and serial no.; two tyres cannot share a position; total cost is 0 or more with up to 2 decimals.
- **BLOCKS:** a vehicle number is unique in the plant; a phone number has 10 digits; a GSTIN 15 characters; go-live tyres load only before any tyre history.
- **NEVER BLOCKS:** sealing a challan, the gate goods-out, and dispatch. If the trip link fails, the seal stands and **Transport not linked — Retry** shows on the challan.
- **FLAGS:** **Previous day open** when a challan joins a trip that was opened on an earlier day; **Opening gap** when the opening km is above the last closing km (unlogged km); **Awaiting km** when a trip has been open over 24 hours.
- **AUTOMATIC:** one open trip per vehicle; trip numbers are TR/YY/NNNN, per plant, the year starting 1 April; a trip's cost is shared over its challans by kg; rounding is to 2 decimals at the end only.
- **AUTOMATIC (reminders, once a day each):** to Transport and the plant head when a trip has been open over 24 hours with no closing km; when a vehicle document or a driver's licence expires within 15 days (or has expired); when a service is due by km or by date. Each notice opens the right screen.
- **Who can do what:** masters (vehicles, drivers, transporters, fuel stations): Plant Manager, Transport. Trips: Transport, Dispatch, Plant Manager. Edit a closed trip: Plant Manager. Fuel, maintenance and driver pay: Transport, Plant Manager. Reports: Plant Manager, Transport, Accounts (read only). Owner and Admin can do all of it.

## Sample
**Fuel rate per km.** GJ-15AV-7527 (a CNG tempo) ran 4,221 km in the month and took 707.87 kg of CNG at ₹82.16 per kg.

| Step | Working | Result |
|---|---|---|
| Fuel cost of the month | 707.87 kg x ₹82.16 | ₹58,159 |
| Fuel rate per km | ₹58,158.60 / 4,221 km | ₹13.778 per km (the app keeps the exact figure and rounds only at the end) |
| Mileage | 4,221 km / 707.87 kg | 5.96 km per kg |

**One trip, two customers.** Trip TR/26/0412, vehicle GJ-15AV-7527, driver Anil Kumar, carries SO/26/11/14 for Sharma Tubes Pvt Ltd (1,200 kg) and a second challan for Bharat Paper Mills (800 kg). Opening km 67,971, closing km 68,246, so the actual km is 275 (the route is 2 x 135 = 270, so +2%, no flag). Expenses: ₹200 unloading and ₹200 lunch / dinner (₹400) and ₹150 driver incentive.

| Step | Working | Result |
|---|---|---|
| Fuel part | 275 km x ₹13.778 | ₹3,789.06 |
| Trip expenses and incentive | ₹400 + ₹150 | ₹550 |
| Trip cost | ₹3,789.06 + ₹550 | ₹4,339.06 |
| Cost per kg | ₹4,339.06 / 2,000 kg | ₹2.17 per kg |
| Sharma Tubes Pvt Ltd | 1,200 kg of 2,000 kg | ₹2,603.44 |
| Bharat Paper Mills | 800 kg of 2,000 kg | ₹1,735.62 |

**Mileage check.** A vehicle with 120 km of closed trips in a month and 12 L of fuel shows a mileage of 10 km/L.

**Spare change.** On 31 Oct the forklift gets 4 new tyres: one **Spare change** entry, four spares (positions FL, FR, RL, RR, serials typed as printed, such as 00B17), total ₹48,000. The tyre register shows each tyre with its serial and, later, its km run.

## Common questions
**Q: The vehicle I need is not on the challan list.** A: Add it in Masters › Transport (plant head or Transport). For a hired vehicle use the **Transporter** mode and type its number.

**Q: The vehicle is not in the master but the truck must go.** A: On the challan type its number and press **Use number** (and the driver's name with **Use name**). The challan seals. The challan then waits in **Unlinked challans** on Trips until the vehicle is added in Masters › Transport and linked.

**Q: Two challans left on one vehicle. Is that one trip or two?** A: One trip. The second challan joins the open trip. If it is really a separate run, tick **Start a new trip instead** on the challan.

**Q: A trip says "Previous day open". What do I do?** A: The vehicle's earlier trip was never closed. Close it with its closing km (the challan can also ask for it). The dispatch was never stopped; the flag is only information.

**Q: The closing km is refused.** A: It is below the opening km. Check the odometer. If the opening km itself is wrong, the plant head can correct the earlier trip, or the vehicle's opening reading.

**Q: What is "unlogged km"?** A: A gap between one trip's closing km and the next trip's opening km: the vehicle ran without a trip. Log pickups, returns and service runs with **New trip** so the gap does not appear. The Km run report shows it apart.

**Q: Why is a customer pickup in the report at ₹0?** A: The customer collected the goods, so we spent nothing. The kg are still counted for that customer.

**Q: The mileage report is blank for a vehicle.** A: No fuel was entered for it that month. Enter the fills on **Fuel**.

**Q: Can I change a closed trip?** A: Only the plant head, with a reason, which stays in the trip history.

**Q: Why is the driver's Total not what he takes home?** A: Advances are taken off in **Net payable**, not in Total. Salary is not included unless entered as fixed pay.

**Q: What does the gate see for a transporter's truck?** A: Transporter trips are made per challan, and the match works on the vehicle number. If the watchman spells the number differently, the screen says "No open trip for this vehicle". Let the truck go; Transport checks it.

## Related chapters
- Dispatch
- Gate desk and visitors
- Doc Vault
- Masters
- Reports
- System, audit, production season and the guide

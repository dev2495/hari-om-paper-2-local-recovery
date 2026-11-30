# Getting started

> **What it is:** How to sign in, read the header bar, find pages in the sidebar, pick your plant and set light or dark mode.
> **Who uses it:** Every role.
> **Where:** Login page, then the header bar and sidebar on every page. Appearance help: Sidebar > Overview > Guide (route /help/appearance)

## At a glance
- Sign in with the **Username** and **Password** your Owner or Admin gave you. Sessions end after **15 minutes** without activity; signing in again takes you back to the same page.
- Each role lands on its own start page and sees only its own sidebar pages.
- The header bar holds search (**Jump to workspace**, Cmd+K or Ctrl+K), the season pill, theme and appearance, the month chip, the role switcher, the bell, the plant switcher and the page guide.
- Owner and Admin can view **All Visible Plants**, but that view is read-only. Any page that writes data asks you to pick one plant first.
- Theme (System, Light, Dark) and table density are saved on this device only. They never change your records or permissions.

## The flow

```flow
title: First minute in TubeOS
Open TubeOS -> Username and password -> Open ERP -> Your start page -> Check plant and season -> Open your page from the sidebar or Cmd+K
after Your start page: Idle 15 min -> Signed out -> Sign in again -> Same page reopens
```

Under the sign-in box a link, **New here? Read the help guide**, opens the handbook without signing in. After **Open ERP** you land on your role's start page. Check the plant name and the season pill, then open your work from the sidebar or the search. If the phone or PC is left idle for 15 minutes, you are signed out; when you sign in again the page you were on (for example a scanned job card) opens again.

## Screen tour

![Alt: Guide page showing the Sales Order and Release guide with the header bar on top and the sidebar on the left](../screens/guide-page.jpg)
*Figure: A normal TubeOS page. The sidebar on the left lists the groups Overview, Operations, Quality, Purchasing, Stores & inventory, Design, Reports and Foundation, with the user's name and role at the bottom. The header bar runs across the top. This page is the in-app Guide, opened on the Sales Order and Release guide, with a guide library on the left and a five-step working sequence.*

What you see, header bar from left to right:
1. **Collapse navigation** button: makes the sidebar narrow to give tables more room. Click again to **Expand navigation**.
2. **Page path** (breadcrumb): group › page › record, with a back arrow. Click a part to go back up.
3. **Jump to workspace** (⌘ K): search box that opens any page your role can use. See "How to find a page".
4. **Season pill**: **Rest of year** or **Monsoon**, the season used for new releases in both plants. It links to the Production season page. Only the Owner changes the season.
5. **Sun / moon button**: switches light and dark in one click.
6. **Appearance settings** (sliders icon): Theme **System / Light / Dark** and **Table density Comfortable / Compact**.
7. **Month chip**: shown to the Owner, Admin, Plant Manager, Planner and Store. **Close Sep** (amber) means September has ended and is still open; it opens Month-end close (Planner and Store go to the stock book). **Sep closed** (green) shows the last closed month; **Books open** means no month is closed yet. Entries dated in a closed month are refused.
8. **Role switcher**: shows your role. If your login has more than one role, pick another role here and you jump to that role's start page.
9. **Bell**: your inbox in a pop-up, with the unread count (red when something is urgent). See Dashboard and inbox.
10. **Plant switcher** (Owner and Admin only): **Plant A**, **Plant B** or **All Visible Plants**.
11. **Book icon** (Open page guide): opens the Guide for the page you are on.

Sidebar:
1. **Groups**: click a group name to open or close it. The group of the page you are on opens by itself, and the number beside a closed group is how many pages it holds for you.
2. **Sub-pages**: the open module shows its own pages underneath (for example Orders shows **Orders** and **Order close reasons**; Planner shows **Planning overview**, **Winder planning**, **Oven planning**, **Process planning**, **Slitting planning**).
3. **Badges**: **Inbox** unread count; **Orders** count of draft orders (amber); **Job Cards** overdue cards (red); **QC desk** open QC holds (amber).
4. **User box**: your name, your active role and the **Logout** button.

![Alt: Workspace and Appearance guide page with four steps: choose a workspace, find a task, set appearance, keep your context](../screens/appearance.jpg)
*Figure: The Workspace and Appearance Guide (Guide › Appearance). It explains in four steps how to choose a workspace, find a task with Cmd/Ctrl + K, set appearance and keep the right plant and role. Buttons on the top right: Download PDF guide and Full client handbook.*

What you see:
1. **Guide library**: one guide per workspace (Control Room, Sales Order and Release, Specification, Purchase and Vendor, and more), with a **Find a workflow…** search.
2. **Working sequence**: the steps of the selected guide; **Open workspace** goes to that page.
3. **Download PDF guide** and **Full client handbook**: the whole handbook as a PDF and as a web page.
4. **Three tabs** above the guide: **This page's guide**, **Full handbook** (the whole handbook inside TubeOS, with search) and **Chapter PDFs** (download one chapter or all). The sidebar **Guide** link opens **Full handbook**; the book icon in the header opens **This page's guide**.
5. **Read the full chapter** button: opens the handbook chapter for that page, with screens, a worked sample and common questions.

![Alt: Phone view of the dashboard with menu button, search, theme, appearance, bell and plant in the top bar](../screens/m-dashboard.jpg)
*Figure: TubeOS on a phone. The top bar shrinks to a menu button, a search button, the sun/moon button, appearance, the bell with 99+ and the plant switcher (Plant A). The page below is the same start page as on a PC, stacked in one column.*

What you see:
1. **Menu button** (three lines): opens the sidebar as a panel; your role switcher and **Logout** are at its bottom.
2. **Search button**: the same Jump to workspace search.
3. The season pill, month chip and role switcher are hidden on a phone to save space.

![Alt: TubeOS login page](../screens/login.jpg)
*Figure: The sign-in page. Type your work email and password, then press Enter.*

## Step by step

### How to sign in
1. Open the TubeOS address in Chrome (PC or phone).
2. Type your **Username** and **Password**. The password box has a show/hide eye.
3. Press **Open ERP**. While it works the button reads "Signing in…".
4. If the details are wrong, a red message shows under the password. Ask your Owner or Admin to reset it; TubeOS has no self-service password reset.
5. You land on your role's start page (table below). If you came from a scanned QR code or a link, that page opens instead.

### How to sign out
1. Click the **Logout** icon in the user box at the bottom of the sidebar (on a phone: menu button › **Logout**).
2. You return to a plain login page. Always sign out on a shared floor tablet; floor-form drafts saved on the device belong to your login only.

### How to use the workspaces sidebar (30 Nov 2026)
The sidebar was regrouped: 64 links became **8 workspaces** (Home, Sales, Production, Quality, Purchase, Stores, Dispatch & transport, Reports) with **Settings** and **Guide** at the bottom. Same pages, same addresses, same access: nothing was removed. Each role sees only the workspaces and pages it can open (a Watchman still sees only the Gate desk).
1. Click a workspace. Only the one you are in stays open, so you see 8 lines plus that workspace's pages.
2. Click the workspace name to open its **home page**: a card for every page in it, with one line on what it is for and its tabs.
3. Some small pages became tabs of a bigger page: **Job card manager** is the **Manage** tab of Job cards; **Fuel**, **Maintenance** and **Driver pay** are tabs of **Vehicle costs**; **Invoice differences** and **Debit notes** are tabs of **Bills & claims**; **Material standards**, **Stage rules** and **Production season** are tabs of **QC rules**; **Stock alerts** and **Reorder rules** are tabs of the **Stock** pages. Old links and bookmarks still work.
4. **All reports** (Reports workspace home) replaces the long list of report links. It has search and groups by area; star any report to keep it as a shortcut. Since the second release of 30 Nov 2026 it lists **15 reports** (was 23); the old report addresses still open the page that took them over (see the Reports chapter). The Owner lands on the **Owner daily pack** after signing in.
5. **My shortcuts**: click the star beside any page to add it at the top of the sidebar. Each role starts with a few. They are saved to your login, so the phone shows the same ones.
6. A **red dot** on a closed workspace means something waits inside it (for example approvals pending).
7. The **?** on a page opens that page's chapter in the handbook. **Settings** (Owner and Admin) holds Masters, System, Audit and Job card layout.

### How to search for pages and records (Ctrl K, 30 Nov 2026)
1. Press **Ctrl+K** (or **Cmd+K**) and type. Besides pages, the search now finds records: sales order, job card, AIT reel, GRN, vendor and customer. You see only records your role may open.
2. If one source is slow (more than 2.5 seconds) the others still show.

### How to find a page (Jump to workspace)
1. Click **Jump to workspace** or press **Cmd+K** (Mac) / **Ctrl+K** (Windows) on any page.
2. With an empty box you see **Quick jump**: your first ten pages.
3. Type a word, for example "inward", "quality" or "calendar". Results show only pages your role may open.
4. Press **Enter** to open the first result, or **Arrow Down / Arrow Up** to move and **Enter** to open. **Esc** closes the box.
5. If nothing matches: "No matching workspace in your role." The search only opens pages; it never creates or changes records.

### How to switch role (logins with more than one role)
1. Open the role box in the header (on a phone, at the bottom of the menu panel).
2. Pick the role. You go to that role's start page and the Dashboard and Inbox queues follow that role.
3. Your sidebar does not shrink: it always shows the pages of every role your login holds. Switching role never changes who you are; for example, you still cannot approve an order you entered yourself (unless you are Owner or Admin).

### How to pick one plant (Owner and Admin)
1. Click the plant switcher on the right of the header.
2. Under **Select Plant**, choose **Plant A** or **Plant B**. **All Visible Plants** is marked "read-only scope".
3. The page reloads in that plant. Check the name in the switcher before entering anything.
4. Other roles have no switcher: your login decides your plant. If a scanned label belongs to another plant your login may open, TubeOS switches for you and says "Switched to Plant B for this label."

### Why a page says "select one plant"
Stock, purchases, receipts, planning and approvals belong to one plant. When the Owner or Admin is in **All Visible Plants**, those pages show a message such as "Choose one plant", "Pick one plant in the top switcher before approving", "Select one plant before scheduling" or, in the Owner's Action center, "Purchase queues need one plant — pick it from the plant selector." Pick the plant in the header and the page works normally. Reading lists across plants is fine; writing is not.

### How to set light, dark or System appearance and table density
1. For a quick change, click the **sun / moon** button. Light becomes dark, dark becomes light.
2. For the full choice, click **Appearance settings** (sliders icon). The panel says "Saved on this device only."
3. Under Theme choose **System** (follow the phone or PC setting, changing live when it changes), **Light** or **Dark**. New devices start on System.
4. Under **Table density** choose **Comfortable** (more space) or **Compact** (more rows on screen) on pages that support it.
5. Click outside the panel or press **Esc** to close it.
6. Job cards, spec print views and anything you print always stay white paper, even in dark mode.

### How to open help for the page you are on
1. Click the **book icon** at the far right of the header (hidden on very narrow phones).
2. The Guide opens on the guide for that page, with its working sequence, field rules and control checks.

## Rules the system enforces
- Session ends after 15 minutes without activity (automatic). The message reads "Your secure session ended after 15 minutes without activity. Sign in again to continue." If your access was changed, you see "Your session expired or your access was updated. Please sign in again."
- Pages your role cannot use are not in your sidebar or search. A direct link to such a page shows that it is not open to your role (BLOCKS).
- All Visible Plants is read-only; writing needs one plant (BLOCKS the write with a "pick one plant" message).
- Theme and density are stored in this browser only; another device keeps its own setting (automatic).
- Each role lands on its own page after sign-in or role switch (automatic).
- **Reasons are picked, not typed.** Wherever a screen asks why (a short close, a rejection, a hold, a cancel, a correction), you choose a code from a list and may add a note. Codes with OTHER need a note of at least 5 characters. Missing codes are added in Masters › Reason codes by a Plant Manager, Admin or the Owner (BLOCKS a save without a code).
- **Operators are picked from your department.** Floor forms list only the active employees of the stage's department in Masters › Employees (BLOCKS anyone else).

### Start page by role

| Role | Start page after sign-in |
|---|---|
| Owner | Owner daily pack (Reports, from 30 Nov 2026 second release; before that, Owner command centre, the Dashboard with Company KPIs and Action center) |
| Admin | Admin workspace (System health) |
| Plant Manager | Job cards |
| Planner | Planning board, Winder |
| Sales | Orders (sales orders) |
| Dispatch | Dispatch desk |
| Quality Control | QC desk |
| Inward QC | Incoming QC |
| In-process QC | QC desk (stage QC) |
| Store | Stock overview (Inventory) |
| GRN / Goods Receipt | Goods inward |
| Raw Material Issue | Reel & coil issue |
| Operator | Dashboard ("My work") |
| Watchman (gate) | Gate desk (the only page this login opens) |

### Which roles see which sidebar pages
Every role except Watchman sees **Dashboard**, **Inbox**, **Guide**, **Purchase requisitions** and **Stock counts & book**. A **Watchman** login sees only the **Gate** desk. The Owner and Admin see every page; **Production season** is the Owner's only. The other roles see these pages as well:

| Role | Extra sidebar pages |
|---|---|
| Sales | Orders, Job Cards, QC desk, Holds & inspections, Customer complaints, Dispatch, Intelligence, Sales pulse, Customer 360, Dispatch & SLA |
| Planner | Orders, Job Cards, Job card manager, Planner, Log output, Purchase orders, Purchase planner, Open POs, RM inward calendar, Expected arrivals, Create purchase order, Purchase reports, Issue history, Inventory, Genealogy, Stock Alerts, Intelligence, Operations command, Throughput, Planning performance, Plan vs actual, Employee performance, Inventory intelligence, Slitting report |
| Plant Manager | Orders, Job Cards, Job card manager, Planner, Log output, Log QC, Month-end close, QC desk, In-process QC, Holds & inspections, Customer complaints, Purchase orders, Purchase planner, Open POs, RM inward calendar, Expected arrivals, Create purchase order, Invoice differences, Debit notes, Purchase reports, Goods inward, GRN register & labels, Doc Vault, Gate (Gate desk, Bills inbox, Gate register), Reel & coil issue, Material issue, Issue history, Inventory, Genealogy, Manual FG, Stock alert policies, Stock Alerts, Intelligence, Operations command, Throughput, Planning performance, Plan vs actual, Employee performance, Sales pulse, Inventory intelligence, Supplier & reels, Slitting report, Quality analytics, Tooling ledger |
| Operator | Job Cards, Log output, Log QC |
| Transport | Trips, Fuel, Maintenance, Driver pay, Reports, Vehicles & drivers |
| Accounts | Transport reports (read only) |
| Quality Control | Job Cards, Log QC, Doc Vault, QC desk, Incoming QC, In-process QC, Holds & inspections, Customer complaints, Material standards, Process stage rules, Intelligence, Quality analytics |
| Inward QC | QC desk, Incoming QC, Holds & inspections, Material standards, GRN register & labels, Doc Vault, Quality analytics |
| In-process QC | Job Cards, Log QC, QC desk, In-process QC, Holds & inspections, Quality analytics |
| Store | QC desk, Holds & inspections, Customer complaints, Purchase orders, Purchase planner, Open POs, RM inward calendar, Expected arrivals, Create purchase order, Invoice differences, Purchase reports, Goods inward, GRN register & labels, Doc Vault, Reel & coil issue, Material issue, Issue history, Inventory, Genealogy, Manual FG, Stock Alerts, Dispatch, Intelligence, Inventory intelligence, Supplier & reels, Slitting report |
| GRN / Goods Receipt | Purchase planner, Open POs, RM inward calendar, Expected arrivals, Goods inward, GRN register & labels, Doc Vault, Issue history, Inventory, Genealogy |
| Raw Material Issue | Reel & coil issue, Material issue, Issue history, Inventory, Genealogy, Slitting report |
| Dispatch | Orders, Job Cards, QC desk, Holds & inspections, Customer complaints, Genealogy, Dispatch, Doc Vault, Intelligence, Dispatch & SLA |
| Watchman (gate) | Gate desk only |
| Owner, Admin | Everything (plus Gates & QR posters, Specifications, Packing setup, Masters, System, Audit, PO approvals, Opening stock, RM Costing, Owner daily pack, Employee performance) |

Report names in this table are the names before the second release of 30 Nov 2026. Reports are now 15 (Intelligence, Operations command, Throughput, Planning performance and Sales pulse became Owner daily pack, Production, Plan vs actual and Sales); see the Reports chapter.

Seeing a page does not always mean you can change everything on it. For example, Sales can open Dispatch but only the Owner, Admin and Dispatch make a challan.

## Sample
Ramesh is a Planner who also covers Sales on Saturdays, so his login has both roles.
- He signs in and lands on the **Planning board** (Planner comes first).
- He opens the role box and picks **Sales**; TubeOS opens **Orders**.
- He presses Ctrl+K, types "calendar" and opens **RM inward calendar**, which he sees because his Planner role has it.
- At 1:30 pm he leaves for lunch. At 1:50 pm the page asks him to sign in again; after signing in he is back on the RM inward calendar.

## Common questions
**Q: A form asks "Choose why". What do I pick?** A: The reason that fits best from the list. If none fits, pick the OTHER code and write a short note. Ask a Plant Manager, Admin or the Owner to add a new code if it comes up often.

**Q: I scanned a box label. What opens?** A: The box page: its pcs, where it is (packed, dispatched or kept as surplus), its QC flags and its job card. Phone cameras and the in-app **Scan** both work.

**Q: I cannot find a page my colleague uses.** A: It belongs to a role your login does not have. Ask the Owner or Admin to add the role in System › Users.

**Q: The plant switcher is missing.** A: Only the Owner and Admin can switch plants. Your plant comes from your login.

**Q: The page says "pick one plant" but I only have one plant.** A: You are probably in **All Visible Plants** (Owner/Admin). Choose Plant A or Plant B in the switcher.

**Q: Text looks wrong in dark mode.** A: Click the sun/moon button to go back to light, or set Appearance › **Light**. Tell the Admin which page looked wrong.

**Q: My phone keeps signing me out.** A: That is the 15-minute safety rule. Signing in again returns you to the same page.

**Q: What does the amber "Close Sep" chip mean?** A: September has ended but has not been closed. The Owner closes it in Month-end close after the count is approved.

**Q: I switched role but the sidebar did not change.** A: The sidebar always shows the pages of all your roles. The role switcher changes your start page and work queues.

## Related chapters
- Welcome to Hari Om TubeOS: the big picture
- Dashboard and inbox
- Using TubeOS on a phone
- A day in the life

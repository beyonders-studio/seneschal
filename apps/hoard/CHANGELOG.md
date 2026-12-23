# Changelog

All notable changes to Hoard are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and Hoard uses
[semantic versioning](https://semver.org/).

## [Unreleased]

## [0.12.0] - 2026-12-20

### Added

- **Adjust stock from an item's page.** A material's, base's or product's stock table has an **Adjust stock** button beside **Move stock**, which adds a change by hand to that item, or to a variation picked on a product's page, without searching for it.

### Changed

- **Hoard's API follows the same standard as Initiative's.** A list answers its records under `items`. A refused request answers a standard error (RFC 9457) that names its reason in `code`. Settings, materials, bases, products, variations, property values and store products are changed with `PATCH`, which keeps whatever you don't send; `PUT` replaces the whole of what it names. An AI assistant's `update_` tools work the same way.
- **A production run given no expiry takes it from what it used.** Completing a run whose expiry is blank gives the lot it makes the earliest expiry among the lots it consumed, counting an opened lot's shortened one; lots that never expire don't count. An expiry set on the run still wins, and clearing it on a completed run returns the lot to the one its ingredients give. The run's page shows that expiry.
- **The phone app needs Android 8 or later.** It was Android 7. This release comes with a new version of the app to install.

### Deploying

- **Update Hoard and Initiative together.** This Hoard needs the Initiative release that moves its API to the same standard, and earlier versions of Hoard can't reach contacts and files in that release.

## [0.11.1] - 2026-12-16

### Changed

- **Hoard is in beta again.** A server's platform owner picks the communities that can find and use it, or, from Initiative 0.84.1, opens it to every community. One that added Hoard and isn't picked stops seeing it; nothing is deleted, and it comes back once picked.

## [0.11.0] - 2026-12-15

### Changed

- **Hoard is out of beta.** Every community can find and install it.

### Deploying

- **Hoard names the release it runs** at `/.well-known/initiative-plugin.json`. Initiative 0.84.1 reads it to run only that release, and stops running a Hoard that names none, so update Hoard before Initiative.

## [0.10.0] - 2026-12-10

### Added

- **What to make next plans for your coming selling events.** Each event is expected to sell what its past editions did, the ones with its name once the year is left out, scaled by how its attendance, tables and days compare with theirs, the latest counting most. An event with no past editions takes what all your past events sold per person, table and day. It is planned for the top of its expected attendance. Its units are split among your products by what each sold at past events, so a product you no longer make leaves its share to the others. A cancelled event doesn't count. An event's sales are what was rung up in person at its store location on its days. **For events** shows how much of what's needed is for them.
- **Hoard plans week by week.** Each run is planned for the week it must start in for its stock to be ready: for each coming event, its days to prepare before it starts, and for online sales on to your last coming event. What to make next lists the runs to start this week, the events each is for (**For**) and the day their stock must be ready (**Ready by**). Production hours ahead counts each later run in the week it starts, and materials to order says a material is needed on the day the first run that would run short starts.
- **Connect Shopify through the Shopify plug-in.** Install the Shopify plug-in and connect your store there, then connect **Shopify store** under Hoard's connections in Initiative: Initiative asks you to let Hoard use the plug-in, and Hoard works with the store through the plug-in's connection, with no Shopify app of your own. A store connected the old way, now **Shopify (your own app)**, keeps syncing; connecting the same store through the plug-in moves it there in place, and its own app's connection can then be cleared. Through the plug-in, Hoard hears orders, products and stock change from the plug-in. Draft orders are read at the next reconcile instead, and a return processed or closed, or a part of an order moved or rescheduled, once the order next changes. Hoard now asks to use the Shopify plug-in, and needs Initiative 0.84.0.
- **Set Hoard up for a pottery, glass or other making studio.** The first time Hoard is opened, choose **Pottery, glass and maker studio**, then say whether you work in clay, in glass, and whether you teach classes in each. Clay adds categories for clay, glaze materials, colorants and commercial glazes, the glazes and slips you mix and your bisqueware, each material's cone range, and a hold for pieces awaiting a leach test. Glass adds sheet glass, rods, frit, batch and stained glass supplies, fused blanks, and each glass's expansion (COE). Materials that need safety data sheets are kept with them. Classes start with a class kit for each common class, so you can record what they use. Every studio gets categories for finished work and seconds, what each piece is safe for (food, dishwasher, microwave, oven), and the kiln and firing schedule of each run.
- **Change what a run uses before you complete it.** On a run's page, **Add an ingredient** adds something its recipe doesn't list, or more of something it does, in any unit that converts. Each line's menu changes its amount, removes it, or splits part of it onto a line of its own with **Split across lots**, so one ingredient can come from more than one lot. The recipe stays as it is. An AI assistant can add and split a run's lines too.

## [0.9.0] - 2026-12-07

### Added

- **Mark the events you sell at.** On an Initiative calendar event, such as a convention or a market, choose **Selling details** and say how many people are expected (a range), how many tables you have, which store location its sales are rung up at, and how many days before it you need stock ready. Hoard keeps them with the event's dates and shows them in a **Selling event** section you can add to the event's view. Leave a detail blank to keep what's there. Hoard follows a move or a new name as soon as it's made, and deleting the event cancels it until it's restored. It also checks each event that isn't over yet every 15 minutes, which is all it does on a server where Hoard has no public address of its own. Hoard now asks to read your community's calendars.
- **Materials to order says how many to buy** in each material's purchase unit, rounded up to whole ones: 5 bags, not 2,270 g.
- **What to make next leaves out a product your store holds as draft or unlisted**, so a retiring product sells what's left without more being planned. Every variation of a product the store sells is planned.
- **Forward a supplier's email to Hoard** and it files the email with its purchase: the one whose code it names, or the one open purchase from the supplier who sent it. The purchase's page lists its emails and their attachments to download. Emails Hoard can't place wait above **Purchases** for you to pick theirs. Hoard's email address is in its plug-in settings in Initiative, once your community has email. Only people who see costs read them.

### Changed

- **What to make next plans from online sales only.** A Shopify order rung up at your point of sale, such as at a convention, and a wholesale order no longer count toward the sales rate, so a busy event no longer swells the plan for the weeks after it. Hoard reads your recent Shopify orders again on its next reconcile to tell which were sold in person; orders older than Shopify lets Hoard read stay counted as online.
- **Signing in reaches your whole account.** Initiative no longer asks where to open Hoard. With more than one place, you pick one in Hoard, and switch to another from the bar at the top. An AI assistant sees every place, and each of its calls names the one it acts in. Everyone signed in at Hoard's own address, on the phone app or through an assistant signs in again once.

### Deploying

- **Needs Initiative 0.83 or later**, which delivers a community's email to plug-ins and signs people in to a plug-in across their whole account. Update Initiative first.
- **Hoard asks to read calendars** (`calendars:read`); a community's admins approve it when they update Hoard.
- **Calendar changes reach Hoard at once** where Initiative can deliver to Hoard's own address over public `https` (`/v1/deliveries`). Elsewhere Hoard checks every 15 minutes.

## [0.8.0] - 2026-12-04

### Added

- **Hoard keeps Shopify's stock in step.** Every 15 minutes it reads Shopify's stock and puts back its own figure wherever it changed in Shopify rather than by an order: a hand edit, a count, another app, a transfer or receiving. Record those in Hoard; the push log shows what Shopify held.
- **Returns follow what Shopify decides** for each item: restocked comes back into stock, not restocked is written off as returned damaged. Needs your store's app to read returns.
- **A draft order that reserves stock holds it in Hoard** until the reservation ends or the draft becomes an order. Needs your store's app to read draft orders.
- **A warning when two store locations sell from one Hoard location**, since together they could sell more than you have.
- **Time a production run's labour** with a timer you can pause, resume and reset. Completing the run fills in its labour minutes, which you can still change.
- **A purchase line shows its total cost**, and you can type the total in place of the unit cost. Its quantities name their units.
- **A new purchase line starts from what its item cost last time**, with a note naming that purchase. A cost you've typed is never replaced.
- **Add a material or product from wherever you search for one**: type a name that isn't there and choose **Add “…”**.

### Changed

- **An unpaid Shopify order holds its stock** as soon as it's placed, as Shopify does. Auto-manufacture still waits for payment.
- **A prepaid subscription holds only the deliveries that are due**, each made on its day if it's made automatically; this needs your store's app to read fulfilment orders. A subscription app's $0 delivery orders are held once, not twice.
- **With several store locations, each order's stock is held where Shopify will ship it from**, and follows Shopify when it moves.
- **Hoard doesn't set stock that Shopify doesn't count**: an untracked product, such as a club or made to order, or a location that doesn't stock it. The push log says why.
- **You sync a Shopify store from its connection in Initiative.** Saving the connection opens the sync guide: where each store location's stock goes, what each field fills, then **Sync now**. **Sync with Shopify** opens it again until the store syncs.
- **Stores settings keep what you change after the sync**: locations, fields, differing values and the push log. Hoard reads new store locations every 15 minutes, and disconnecting in Initiative stops the sync, keeping what it brought in.
- **Each section has an icon** beside its name.
- **Tables fit a phone**, showing what matters most of each row; a wider screen shows the rest.
- **Numbers show two places at most**, and a whole one none: $12.00 reads $12. Hoard still keeps every amount exact.

### Fixed

- **What Shopify restocks comes back in Hoard**, once, at the Hoard location it sells from. Cancelling an order no longer brings back what was sent, and an order sent from a location that sells nothing from Hoard takes no stock.
- **Every delivery of a long prepaid subscription ships in Hoard**, not just the first 8.
- **Hoard stops pushing stock that Shopify works out itself**, such as a bundle's.
- **A Shopify change in the same second Hoard last read the store** is no longer missed.
- **Products from Shopify keep their category**, taken from the store's product type and following it when it changes there.
- **A base or material without a picture shows where to add one.**
- **An order opens again when its shipment holds items picked in different ways.**

### Deploying

- **Needs Initiative 0.82 or later**, which draws a connection's sync guide. Update Initiative first.
- **Hoard reports its metrics** at `/api/v1/metrics` to a scrape presenting the token in `METRICS_TOKEN`, which the listing declares. Without the token, the route isn't there.
- **Shopify permissions to read returns, draft orders and fulfilment orders are optional**: without each, that part works as before.

## [0.7.0] - 2026-12-03

### Changed

- **Each page lists its sections in a column beside it**, under the search box, in place of the row of tabs. Stock groups them under **Items**, **Stock in and out** and **Safety**. On a narrow screen they stand in a row above the page.
- **A record's page uses the width.** Its details sit in rows, its tables in a wide column, and its short parts, such as its picture, allergens, notes and where it's used, in a column beside them. Its runs, purchases, adjustments and stocktakes are tabs under **History**.
- **Every list and table looks and works like Initiative's.** The search box and the pages sit inside the table. A list shows 20 rows a page to begin with, and you can choose 10, 20, 50 or 100; Hoard remembers your choice on that device.
- **Settings are in groups**: General, Money, Catalogue, Places and reasons, Stores and tasks, and Backup and import, each a short page of its own. A table of settings narrows to fit a small screen, its choices wrapping.
- **The Stocksmith import lays its files side by side**, and what it will make beside what to fix first. A problem found on many rows is listed once, with its rows.
- **Reports put the short ones side by side**, and every report is a table.
- **Quantities are rounded for reading**, to two places, or to three figures for a small amount, so 253.588235 g reads 253.59 g. Hoard still keeps them exact.
- **A purchase unit reads "1 oz is 28.35 g"**, rather than "oz of 28.35 g".

## [0.6.0] - 2026-12-03

### Added

- **The Stocksmith import brings your bases' stock.** Add Stocksmith's components export beside the others. Each base takes its unit, category, description and low stock limit from it, and is made even without a recipe. With a day chosen, its stock on hand starts at the main location, at what a unit of its latest batch cost. A base Stocksmith shows below nothing starts empty.
- **Pictures in the stock lists.** Products, materials and bases show a thumbnail beside their name. A product a synced store sells shows the store's pictures, in the list and on its page. They change in the store, or under **In your stores**, and Hoard keeps no pictures of its own for it. Lists laid out before now can add the **Thumbnail** column under their layout.

### Changed

- **Setting up the Shopify app includes turning on bulk queries.** The help beside the Shopify connection has a new step: under the app's **Settings**, open **Access requests** and choose **Enable bulk queries**. A sync needs them.
- **The sync guide is wider**, so what each field fills isn't cut off.

### Fixed

- **Hoard says when the community has no Community contacts plug-in.** Adding a supplier, by hand or by an import, said only that Initiative didn't let Hoard add the contact, since Initiative now names that refusal differently.
- **Running the Stocksmith import again gives a material its supplier** where the first run couldn't add the contact, as when the Community contacts plug-in wasn't installed yet. A material that already has a supplier keeps it.
- **The Stocksmith import brings stock on hand unless you turn it off.** It started off.
- **The sync guide shows each allergen the store lists, beside the allergen it means in Hoard.** It showed only the values Hoard couldn't pair, without their names, so it looked as if nothing had matched. Check the ones Hoard paired by name, and pick the rest.
- **Choosing allergens for a field already synced as something else pairs its values by name**, instead of leaving every one unpaired.
- **A sync refused bulk queries says how to turn them on**, instead of saying the store's app is missing permissions.
- **Hoard keeps working when left open in Initiative.** After a quarter of an hour, every request failed until the page was reloaded, so a long sync stopped showing its progress. Hoard now asks Initiative for a fresh sign-in and carries on.

## [0.5.2] - 2026-12-03

### Changed

- **Setting up the Shopify app says what to put in its URLs.** The help beside the Shopify connection says Hoard doesn't use them: give App URL Hoard's own address, turn off embedding, and leave the redirect URLs empty, so opening the app from Shopify's admin doesn't show an error.

### Fixed

- **A stock change reaches the store straight away after Hoard restarts.** It waited for Hoard to finish checking every community's stores first.
- **A sync that fails says why.** The store page shows what Shopify said under the error, such as which permission a request needed, instead of only "The store's app is missing permissions Hoard needs". While a sync waits to try again, it says so rather than "Waiting to start".

## [0.5.1] - 2026-12-02

### Changed

- **Shopify's fields start left out.** The sync guide now picks only what Hoard already has for a field: your allergens, your ingredient list, or a property with the same name. Choose **A new property** for each other field you want in Hoard.

### Fixed

- **Opening a menu or a list to pick from keeps your place.** On a long page, such as Settings, it scrolled you back to the top.
- **Category fields can become properties.** Fields that pick from a list, such as Shopify's category fields, offered only **Leave it out**, because Hoard couldn't read the list's entries. Hoard now asks the store's app for the `read_metaobject_definitions` permission. Until the app has it, the store's fields page says a permission is missing.
- A missing permission no longer shows as `{{detail}}` on the stores page.

## [0.5.0] - 2026-12-02

### Added

- **Open Hoard at its own address.** Sign in with your Initiative account in any browser, then choose the initiative to open it in. Signing out of Initiative, or losing access there, signs you out of Hoard too. Deployments set a new secret, `HOARD_SEALING_KEY`; without it, Hoard opens only inside Initiative, as before.
- **Connect an AI assistant to Hoard.** Add Hoard's address followed by `/api/v1/mcp` to an assistant on your computer that supports MCP, and sign in with your Initiative account. It can look things up and add or edit stock, lots, runs, purchases, orders and the catalogue, as you. It sees and changes only what you can, and deletes nothing.
- **Scanning.** A barcode or GS1 label scanned into search opens the lot or item it names. Scan a supplier's label when receiving, an input lot onto a run, and lots onto a shipment; a category can require a shipment's lots to be scanned. Hoard's Android app and Chrome on Android scan with the camera, and a handheld scanner in keyboard mode works wherever a Scan button would. Record GTINs on materials, bases, products and variations.
- **Kits, and recording what was used up,** for work that uses up supplies, such as a facial. A kit lists what one piece of work uses, and Stock › Used takes what was used out of stock, opened lots first. Turn it on in Settings › What Hoard is for. Reports gain *Used against counted*, and cost of goods counts supplies used up on its own line.
- **Opened lots.** Open part of a lot into a lot of its own, and say how long an item keeps once opened. Opened lots are used first and expire by their own date.
- **Warnings before stock expires.** Lots are flagged *Expires soon* and *Expired*, a number of days set in Settings, per category or per item. Hoard tells Initiative each day, as events an automation can act on.
- **Safety data sheets.** Say which materials need one, link each sheet from Initiative's files, and print the binder from Stock › Safety data sheets, which flags a missing sheet and one due for review.
- **Turn off what your business doesn't do.** Settings › What Hoard is for can hide making (recipes, runs and bases) or selling (products, orders and stores). What was recorded stays.
- **A setup wizard, and a starting setup for esthetics and skin care,** with back-bar, chemical and disposable types, categories that warn before lots expire, hazard details, waste reasons, and kits for eight common treatments.
- **Count stocktakes by lot:** count each item, every lot, or some lots as a spot check.
- **Hoard in Initiative's backups.** A community's or an initiative's backup holds what Hoard keeps for it, and restoring the backup brings it back. A store comes back unconnected, to be connected again.
- **Edit the catalogue in a spreadsheet.** Export materials, bases, products and recipes from Reports › Export, and bring them back in Settings › Import. Every change is listed for checking before anything is written.
- **Dashboard widgets.** *Supplies to check* (formerly *Expiring soon*) can list missing or overdue safety data sheets, and a widget for something turned off says so. A counter field asks whether it's drawn as a number, a bar or a clock.

### Changed

- **Connecting a Shopify store says how,** step by step, and a store's refusal says what to fix.
- **The catalogue exports read as spreadsheets,** in CSV only.
- **An import carries on past a row it can't write,** and lists it when it's done.

### Fixed

- **A tile's *Days back* setting is used.** Waste by reason and Planned against actual looked back 30 days whatever a tile said.
- **Billing's plans reach Hoard.** Hoard turned down every plan billing sent, so a community whose plan had ended could still make changes. A plan counts only in the community it was signed for.

## [0.4.0] - 2026-11-17

### Added

- **Import from Stocksmith,** in Settings › Import. Choose Stocksmith's materials and recipes exports, check what they would make and fix any problems the check lists, then import. Materials, bases, products, recipes, suppliers, categories and bins come over, and optionally each material's stock on hand, dated on a day you pick. A base Stocksmith made when a run was short is set to auto-manufacture what's short. Importing again makes only what's missing.
- **Make a base when a run needs it.** Set a base to auto-manufacture, on its page beside its recipe, and a run that uses it makes it first: always, or only what is short at the run's location. A base with a cure time can't be set.
- **Count purchase tax in cost,** in Settings beside overhead, for a business that can't claim back the tax it pays on supplies. A purchase's tax is spread over its lines with the shipping, and turning it on or off works out again what everything bought, and everything made from it, cost.

### Fixed

- **A product that takes your settings' auto-manufacture shows the choice on its page** again.

## [0.3.0] - 2026-11-17

### Added

- **Search all of Hoard** from the top of every page, or press Ctrl K (⌘ K). Find any record by name, notes or any code on it, however the code is written. Scan a label and press Enter to open its record.
- **Units that convert.** Hoard knows the standard units of weight, volume, length and count, and converts between them, so purchase conversions fill themselves in. Add a unit of your own, such as a jar, from any unit field.
- **Recipes by ratio,** as well as by amount, with what a batch makes kept apart for loss. Lines can be written in any unit that converts. **Scale to** an amount of one ingredient, or make as much as one ingredient allows.
- **Recipes can hold products,** so a gift box can be made of an infuser sold on its own too.
- **The recipe, costed:** each line's cost and stock, labour at your labour rate, the batch's cost and one unit's.
- **Types of material, base and product,** each with its own page layout, such as Ingredient or Packaging materials and Made, Bought or Bundle products. A category can name a default type.
- **Buy finished products.** A purchase line can name a product's variation, and a variation records its supplier, their code and the unit it comes in.
- **Receive part of a purchase line,** on the day it arrived. Purchases record when they're expected and show when they're overdue, and take notes.
- **Material and base pages show more:** a picture and notes, bins, what's on order, usage and purchases over time, the recipes that use it, and its history. A base also shows how much your stock could make.
- **Product pages show more:** on hand, committed, available, made, sold and shipped; sales and profit, retail and wholesale apart; cost by its parts beside the price and margin; and its history.
- **Wholesale, read from Shopify.** Orders a company bought through Shopify's B2B count as wholesale. Hoard keeps no prices or customer groups of its own.
- **Overhead and a labour rate** in Settings, which costs and margins count.
- **Move stock between locations,** keeping each lot's number, properties and hold.
- **Consignment.** Mark a location as a shop holding your stock. Its stock counts as yours but isn't available to orders elsewhere or sent to a store.
- **Archive a base or a material,** as you can a product.
- **Call recipes and bases your own words,** such as "formula" or "sub-assembly".
- **A crafts and assembly starting setup,** for jewellery, pins, games and merch.
- **A production run's page shows the whole batch:** labour and materials cost, each ingredient's cost per unit, its notes beside the recipe's method, linked Initiative files, and the orders that shipped its lot.
- **What one unit weighs,** on a material not tracked by weight, so declarations can weigh it.

### Changed

- **Your units become Hoard's standard units** where they name one, and purchases already received keep what they recorded.
- **A tracking unit can't change once something is counted in it.**
- **Every starting setup brings types,** and every record takes its kind's default type. A page you laid out becomes that type's page.
- **Archived products leave the lists and pickers** until you ask for them.
- **Hoard follows its own state in your community.** When Initiative sets Hoard read-only, on hold or deleted, Hoard stops its own work there and changes nothing, and picks up again once Hoard is active.
- **Hoard is in beta.** The platform owner picks the communities that may install it, on a deployment that supports this.

### Fixed

- **Ingredient lists and fragrance allergens weigh what they list,** whatever unit each material is tracked in. One whose weight isn't known is listed last, with an asterisk.
- **Run, order and purchase codes count from your own,** starting at `R-0001`, `O-0001` and `P-0001`.
- **A supplier's lead time counts to the day goods arrived,** not the day the receipt was entered.

## [0.2.0] - 2026-11-15

### Added

- **Sync with Shopify.** A newly connected store waits, untouched, until an admin chooses **Sync with Shopify** in Settings › Stores. A short guide explains what syncing does and lets you choose which Hoard location each store location's stock goes into. The sync then reads the store's products, its last 60 days of orders and its stock and costs into Hoard: matched products take the store's names and SKUs, the others are made in Hoard, and Hoard's counts are set to the store's. Nothing is sent to the store, and the sync carries on if you leave the page, with its progress shown in Settings. **Remove sync** stops it and keeps everything it brought in.
- **Hoard keeps a copy of each store product,** up to date as it changes in the store, so a product's store details show without asking the store each time. Products made in the store after the sync are made in Hoard too; one deleted in the store keeps its Hoard product.
- **A Production planning dashboard** in the marketplace, with five new widgets. **What to make next** turns recent sales (and, once Hoard holds a year of orders, the same weeks last year) into whole batches to make, after what's available, curing and already planned, with the hours they take, and lists the bases those runs need more of. **Materials to order** shows what the runs ahead need beyond what's in stock and on order, and the day to order it by from how long the supplier usually takes. **Production hours ahead** shows the hours of work in each of the next four weeks, **Cost to make** each product's unit cost over its last two runs beside the store's price and margin, for members who see costs, and **Expiring soon** the lots expiring within 30 days.
- **Sales by week,** a widget to add to any dashboard: the units of each product sold each week over the last 12 weeks, without refunds or cancelled orders.
- **Shopify's fields line up with Hoard's.** The sync guide lists each field your store defines for its products and variants, with how many products use it, and suggests what it fills in Hoard: your allergens or ingredient list, a product property with the same name, or a new property of the right kind (category fields that pick from a list become a choice of the same entries). Change any of them, pair allergen values Hoard doesn't recognise, or leave a field out; change them later under Settings › Stores › Show the fields. Properties stay in step both ways: an edit in Hoard is saved to Shopify first, and a change in Shopify comes back into Hoard. Allergens and ingredient lists come from your recipes, so the sync only compares them: where Hoard's differ, Settings › Stores lists the products, and nothing is sent until you choose **Send Hoard's values to Shopify**. After that, a recipe change that changes them is sent to Shopify. Hoard now asks the store's app for the `read_metaobjects` permission.
- **Customer numbers on store orders.** Each Shopify order keeps the store's number for its customer, and nothing else about them. An order's page lists the customer's other orders, and the orders list filters by customer number. Hoard now asks the store's app for the `read_customers` permission.

### Changed

- **A synced store's orders are managed in the store.** Hoard shows them as they stand, with **Open in Shopify** to change them there; you still record which lot each shipment draws and what comes back. Orders you make by hand, and a store's orders while it isn't synced, change in Hoard as before.
- **Editing a store's product in Hoard writes to the store.** A new name, status, SKU or option on a product a synced store lists is saved to the store first, and archiving it archives it there. If the product changed in the store since you opened it, nothing is saved and Hoard shows the store's newer version. A product the store lists can't be deleted in Hoard: archive it, or delete it in the store first.
- A store's locations start with no Hoard location: the sync, or an admin, chooses where each one's stock goes.
- Exports run in the background: Hoard shows each one's progress, then offers its file to download once it's ready. Only the member who started an export can download it, for a week.
- Hoard's pages no longer repeat the tab's name as a heading above their own tabs.

### Fixed

- Changing a product's auto-manufacture setting no longer clears its cure time and its traceability flags.
- **Refunds and edits in your store reach Hoard.** A line refunded or removed before it ships stops holding stock, and the store is sent the new count; one refunded after it shipped stays shipped, and stock comes back when you record the return. An order's page shows what was ordered, what it sells now, and what was refunded.
- **Changes to orders older than 60 days are kept.** Shopify stops answering for an order after 60 days, so Hoard now keeps the change its webhook describes.
- **An older copy of an order never replaces a newer one,** when the store's webhooks arrive out of order.

## [0.1.2] - 2026-11-14

### Fixed

- Hoard starts on a server that runs it from the marketplace package: the image now carries the script that sets up its database logins.

## [0.1.1] - 2026-11-13

### Fixed

- Hoard can be listed in the marketplace: its first release's notes were longer than a listing holds.

## [0.1.0] - 2026-11-13

### Added

- **Bases and recipes.** A base is something you make to use in other things, like a spice blend or cold brew. Recipes hold materials and bases, nest as deep as you need, scale to any batch, and show each line's share by weight. A bundle, such as a gift box, holds the products inside it.
- **Production runs.** Plan a run from its recipe, start it, and complete it with what you actually made: the materials it used come out of stock, and what it made goes in as a lot named for the run. Lots you don't pick are taken by their category's picking rule. Reopen a run to take it back. A run is marked uncosted when a material it used had no cost.
- **Runs and purchases on your project's tasks.** A task can track a run or a purchase and show its status, and **Complete run** and **Received in full** act on it from the task. Automations can make and link those tasks, and start flows when a run starts or finishes, a purchase is placed or received, or stock runs low.
- **Ingredients and allergens.** Mark each material's allergens, or a delivered lot's own. Products and bases roll them up through their recipes, a run's lots show what went in, and ingredients list heaviest first. A material nobody has checked shows as undeclared.
- **Trace any lot back to its suppliers and forward to where it went.** Each lot has a page of its own: what went into it, down to the purchases and suppliers it came from, and everything made from it and every order that shipped it, step by step. Sales that named no lot show where it may have gone.
- **Recall in one action.** Recall a lot, or every lot of an item dated in a range, to see everything made from it and every shipment it reached, then download the FDA's sortable spreadsheet, Canada's plain-text file or a PDF.
- **Holds.** Put a lot on hold with a reason (curing, awaiting test results, suspect, recall or your own) and the date it's ready on. Held stock stays out of picking, runs and shipments and isn't counted as available, so your store and your orders don't sell it, and an order it leaves short shows as short. Release a hold once it's ready, or discard some or all of the lot. A run of something with a cure time puts what it made on hold to cure, and an order can put every lot it drew on hold, with everything made from them. A widget lists the holds ready to check.
- **Picking rules per category.** Each category says which lot goes first: earliest expiry, first in, last in, or always recorded, where every run and shipment names its lot.
- **Link Initiative files to lots, products, materials and bases,** such as certificates and test reports. Several on one lot list together, and each person sees only the files they can open in Initiative.
- **EU fragrance allergens.** Record each fragrance allergen's share in a material or a delivered lot. Products and lots list the ones past the threshold to declare, which is lower for a product left on the skin than for one rinsed off, and name the materials nobody has checked.
- **How long to keep your records.** Tick the rules you keep records for in Settings, and Hoard shows how long your backups need to go back.
- **Choose your kind of business when you first open Hoard.** Admins pick it from a list, and Hoard starts with the units, categories, lot details and waste reasons it uses; "Something else" starts blank. Tea, coffee and drinks adds waste by reason, planned against actual, and an allergen matrix to Reports; Bakery and food, Cosmetics and soap, and Restaurant, café and bar come with their own picking rules and hold reasons.
- **Stock, Production and Reports pages in each initiative Hoard is placed in, and Settings for community admins.** Hoard keeps one set of stock for the whole community, whichever initiative it's opened from.
- **Materials, products and variations,** with SKUs, categories, purchase and tracking units, low-stock limits and product pictures. Each record page shows stock and lots per location, and who added and last changed it.
- **Purchases from your community's contacts.** Receiving a line makes its lot and moves the material's average cost. Discount and shipping are spread over the lines by value, and tax is kept out. Add a new supplier from the picker without leaving the purchase.
- **Orders and shipments.** Take orders from your business customers, picked from your community's contacts, on an Orders page of their own. Send an order in one shipment or several, with its carrier and tracking number; each line leaves the lot you pick, or the one that expires first. Record what comes back: restocked into its lot, or written off as returned damaged.
- **Connect your Shopify store.** The store's owner makes an app for their store in Shopify, and a community admin saves its details under Hoard's connections in Initiative. Hoard checks the store as it connects, and Settings says why when it can't.
- **Your store's products, matched and edited live.** Each store product is linked to what it sells in Hoard by SKU, then title, or by hand. Edit its title, description, status and images from Hoard straight into the store, or add a product to the store as a draft. Hoard tells the store what is available at each location you map, keeps it in step as stock moves, and keeps a log of what it sent.
- **Store orders copied in, and made to order as they sell.** Paid orders hold their stock, bundles split into their parts, and the store's fulfillments become shipments with their lots. Connecting brings in the last 60 days of orders without moving stock, except those still waiting to be sent. Auto-manufacture makes what a paid order sells from its recipe, such as drinks made fresh: always, or only when it is out of stock, for every product or one at a time.
- **Cost of goods, mass balance and certified volume.** Three reports: what the goods cost over a period, as a tax return asks for it; what each item had, took in, made, used, sold and lost, split by a lot property if you like; and how much certified stock, such as fair trade, came in against how much was sold.
- **Adjustments and stocktakes.** Record a change with a reason, or count materials or products (all, a sample, or one category) and confirm each row. Each stocktake shows its accuracy.
- **Reports:** what to reorder and what your stock is worth, plus CSV and JSON exports of every record.
- **Widgets** for stock to reorder, stock value, waste by reason, planned against actual and the allergen matrix, and a **Stock overview dashboard.**
- **Your own properties and layouts.** Admins add properties to materials, products and lots, and choose which fields each list and record page shows. Everyone fills them in.
- **Settings** for units, categories, locations and the contact holding each one's address, adjustment and hold reasons, and your currency.
- **"See costs and prices",** a permission your community's roles hold. Without it, costs and prices stay hidden.


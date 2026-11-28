# BrewPOS pitch: the store never stops

*Narration of the pitch video, told to a retail customer's leadership and architects: why in-store point of sale has to work without the internet, how Couchbase Edge Server and Capella solve it, an architecture walkthrough on the system diagram, and the recorded outage demo. Generated from [`pitch/script.json`](../pitch/script.json) (edit that file, then `make pitch-video`). Voice: Google Chirp 3 HD, en-US-Chirp3-HD-Orus.*

## Opening

Every coffee shop chain runs on its point of sale. When the register stops, the line stops, and so does the revenue.

This is BrewPOS: a point of sale built on Couchbase, where every store keeps taking, making and handing off orders, even when its internet connection to the cloud is gone. And when the connection comes back, everything syncs on its own.

In the next few minutes: why stores need this, the architecture that makes it work, and a recorded demo where we cut a store off from the cloud in the middle of service.

## 1 · The problem

In retail, the store's internet link is the least reliable part of the system. A cut cable, a router reboot, a provider outage, a congested network at the morning rush. Across a chain of hundreds of stores, some store is offline right now.

Most cloud point of sale systems treat a database in the cloud as the only source of truth. Every tap on the register is a round trip to a data center far away. When the link drops, the register freezes, the kitchen screens go blank, and staff fall back to pen and paper.

And the cost lasts longer than the outage. Paper orders have to be keyed in again later, loyalty points go missing, stock counts drift, and head office loses sight of the store.

So the requirement is easy to say and hard to build. The store must run on its own, at local speed. And every change must still reach the central database, reliably and automatically, without anyone in the store doing anything.

## 2 · The Couchbase answer

Couchbase's answer is to put a real database in every store, and let replication do the rest.

Couchbase Capella, in the cloud, is the system of record. Each store runs a small Couchbase Edge Server on its own hardware. Every device in the store reads and writes to that Edge Server over the local network, and the Edge Server syncs with Capella in the background, in both directions.

If the link drops, nothing in the store notices. Changes queue up at the edge, and the moment the link is back, they flow up to the cloud by themselves.

## 3 · Architecture walkthrough

Here's the architecture, top to bottom: the cloud, the link, the store, and the rest of the chain.

At the top is the Capella cluster: one bucket, called brew, with eight collections for stores, menu items, modifiers, employees, customers, orders, order status events and stock levels. It's the system of record for every store in the chain.

> *On screen:* **Capella cluster** · Decision: Bucket `brew`, one scope `pos`, 8 collections · Why: One scope means one App Endpoint and one replication per store.

In front of it sits Capella App Services, the sync gateway. Its sync functions put every document into channels: per store, per station, and per customer. So each store receives only its own data, never the whole chain's.

> *On screen:* **App Services** · Decision: Sync functions route every document to channels · Why: Each store syncs only its own data, never the whole chain's.

Between the cloud and the store runs one continuous, two way replication, limited to this store's channels. It's resumable: if the connection drops, it picks up exactly where it left off. No batch jobs, and no nightly exports.

> *On screen:* **Continuous two-way sync** · Decision: One resumable replication per store · Why: An outage pauses sync; it never loses or duplicates a change.

Inside store 10492, the Couchbase Edge Server is the store's own database and API. It controls which device may read or write each collection, and it keeps working whether or not the cloud can be reached.

> *On screen:* **Couchbase Edge Server** · Decision: Every read and write is local to the store · Why: Local speed always, and no dependency on the internet.

Devices reach it through a small Caddy proxy on the local network, which adds HTTPS, so every browser can hold its live connections open at once.

> *On screen:* **Caddy proxy** · Decision: HTTPS in front of Edge Server · Why: HTTP/2 lets every screen keep its live feed open.

And then the devices: the register, the label station, the espresso bar and warming station kitchen screens, the pickup board and the manager's view. Each screen gets live updates from the Edge Server's changes feed within a second. No polling, and no trip to the cloud.

> *On screen:* **Store devices** · Decision: Live updates from Edge Server's changes feed · Why: Every screen updates within a second, with no polling and no cloud round trip.

Every other store runs the same pattern, with its own Edge Server, receiving only its own channels. An outage in one store affects no one else.

> *On screen:* **The rest of the chain** · Decision: One Edge Server per store · Why: Each store is independent: one outage never spreads.

Two design decisions make this robust. First, devices never talk to the cloud directly, so the cloud can never be a single point of failure for the store.

> *On screen:* **Design decision** · Decision: Devices never call the cloud · Why: The cloud can't be a single point of failure for the store.

Second, the order of work is enforced by the data itself. A kitchen screen only shows an item once its cup label has been printed. There's no coordinator service that could fail.

> *On screen:* **Design decision** · Decision: Label printed → item appears on its station · Why: No coordinator service to run, or to fail.

## 4a · Demo: an order, end to end

Now the demo. We're looking at store 10492, with five screens open, each signed in as a different device. The register is on the left. Across the top are the espresso bar kitchen screen and the label station. Below are the warming station and the pickup board.

> *On screen:* recording 0–3 s · **Five devices, one store** · Each screen is a browser signed in to the store's Edge Server as a different device.

A loyalty customer, Jordan Lee, orders a birthday cake pop and a tall caramel macchiato with two percent milk. The cashier builds the order on the register and submits it.

> *On screen:* recording 3–15 s · **Taking an order** · Register: a cake pop and a tall caramel macchiato for loyalty customer Jordan Lee.

The order is written to the store's Edge Server, and within a second the label station shows one label per item: the customer's name, the item and its options, and the station that will make it. Each label is printed and acknowledged.

> *On screen:* recording 15–24 s · **Labels print** · Label station: one cup label per item, including which station makes it.

Only once its label is printed does an item appear on its station. The macchiato goes to the espresso bar, and the cake pop to the warming station. Each team starts its item and marks it ready, independently.

> *On screen:* recording 24–39 s · **Making the order** · Kitchen screens: each station sees only its own items: queued, preparing, ready.

When the last item is ready, the whole order turns ready on the pickup board, and the customer collects it.

> *On screen:* recording 39–43 s · **Ready for pickup** · Pickup board: the order is ready once every item in it is ready.

Now the cloud side. In Capella, a SQL++ query counts this store's orders. Right now, it says fifteen.

> *On screen:* recording 43–46 s · **The cloud view** · Capella: SELECT COUNT(1) FROM brew.pos.orders WHERE storeId = '10492'

Run it again, and it says sixteen: the order we just placed in the store has already reached the cloud.

> *On screen:* recording 46–50 s · **Synced in seconds** · Capella: 15 → 16. The new order reached the cloud within seconds.

Next, we simulate an internet outage. We pause the App Endpoint that the store syncs with, and Capella shows it as offline. The store is now cut off from the cloud.

> *On screen:* recording 50–64 s · **Cutting the link** · Pausing the App Endpoint: the store can no longer reach the cloud.

## 4b · Demo: the store offline

Back in the store, business carries on. Jordan orders a cappuccino and a matcha latte. The labels print, the espresso bar makes both drinks, and the order is ready for pickup. Same speed, same flow. No errors, and no paper.

> *On screen:* recording 64–88 s · **Offline: service continues** · Offline order: cappuccino and matcha latte, labelled, made and ready, all at local speed.

In Capella, the count is still sixteen. The cloud hasn't seen this order. It's waiting safely in the store's Edge Server.

> *On screen:* recording 89–95 s · **The cloud can't see it** · Capella still counts 16 orders: the new one is queued at the edge.

A third order: a bacon, gouda and egg sandwich. It goes straight to the warming station, and on to the pickup board. The store has no idea the cloud is gone, and neither do the customers.

> *On screen:* recording 96–113 s · **Offline: still serving** · Offline order: food goes to the warming station, then the pickup board.

And the cloud still says sixteen.

> *On screen:* recording 114–124 s · **Two orders behind** · Capella: still 16. Two orders are waiting at the edge.

## 4c · Demo: the link returns

Now the internet comes back. We resume the App Endpoint, and it shows online again. Nobody touches anything in the store.

> *On screen:* recording 126–137 s · **The link returns** · Resuming the App Endpoint: the cloud is reachable again.

Service simply continues. A blueberry muffin is ordered, labelled, warmed and handed off, while in the background the Edge Server reconnects and replays everything it queued.

> *On screen:* recording 137–159 s · **Back online** · Service never paused. Edge Server reconnects and sends its queued changes on its own.

Back in Capella, we run the same query a few times while the Edge Server catches up.

> *On screen:* recording 159–184 s · **Catching up** · Capella: the same query, re-run while the store's queued changes sync.

And within a minute of the link returning, the count jumps from sixteen to nineteen: both orders taken during the outage, plus the one just placed. Every order, with its full status history, is now in the central database, without any human intervention.

> *On screen:* recording 184–192 s · **Everything comes home** · Capella: 16 → 19. Both offline orders, plus the latest one, synced automatically.

## 5 · Recap

So what did we see? The store took, labelled, made and handed off orders at full speed, through a complete cloud outage.

The cloud remained the single source of truth. When the link returned, every order and every status change synced to Capella automatically. Nothing lost, and nothing keyed in twice.

And it's the same architecture in every store: a Couchbase Edge Server at the edge, App Services channels deciding what each store sees, and Capella as the system of record.

## Close

For a retailer, that means no lost sales when the network fails, no manual clean up afterwards, and a central view that's always complete.

Your stores keep serving. Your data always comes home.

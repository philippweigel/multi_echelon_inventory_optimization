# What multi-echelon inventory optimisation actually is

*A plain-language explainer. No formulas, no jargon that isn't defined. If you
run a supply chain and someone has told you that you have too much inventory,
this is the argument they are making — and where it is usually wrong.
Any term you do not know is in the [glossary](glossary.md).*

---

## The short version

- **What it is:** one calculation for the whole supply chain that decides
  *where* safety stock should sit, instead of each site deciding for itself.
- **What it delivers:** the same customer service with less stock. In the case
  study in this repository, about half.
- **Where the money comes from:** first from fixing outdated safety-stock
  numbers, then from holding the buffer in fewer, better places.
- **What it costs:** some internal delivery promises get missed more often.
  Customers do not see it; plant and warehouse managers do.
- **The decision for management:** whether to optimise for inventory, cost or
  cash, and who carries the internal risk.

---

## The problem in one paragraph

Inventory exists to absorb surprise. Demand is not what the forecast said, and
supply does not arrive when it promised. Stock sits between the two so the
customer never notices. Hold too little and you miss orders; hold too much and
you have bought a warehouse full of working capital. Every company solves this,
one item at a time, at one location at a time. **The question this method asks
is different: given that the whole network can hold stock, where should it
sit?**

---

## How almost everybody does it today

Take one item at one warehouse. Look at how variable its demand is, how long it
takes to replenish, and what service level you have promised. A formula gives
you a safety stock number. Type it into the system. Repeat for every item at
every location.

This is **single-echelon** planning — one level at a time — and it is what SAP's
standard MRP does, what the textbook teaches, and what nearly every planner has
been trained on. It is not wrong. It is genuinely good at the job it was built
for.

Its blind spot is in the setup. Each location is asked *"how much stock do I
need to protect my own service?"* in isolation, as though it were the only place
in the network holding anything. Nobody asks *"given that the plant upstream is
also holding stock, and the concentrate works upstream of that, how much do we
need in total, and where?"*

The result is predictable: **every level protects itself against the same
surprise.** You pay for the same insurance three times.

---

## What multi-echelon does differently

A multi-echelon method looks at the whole chain at once — supplier → plant →
central warehouse → regional warehouse → customer — and treats it as one system
with one service promise at the end of it.

It works out, for each stocking point, **either** hold a buffer here **or** rely
on the buffer next door. That decision is the entire method. A stocking point
that holds no buffer is not unprotected; it is protected by someone else's, and
the model has verified that this works.

Two ideas make it cheaper:

**Pooling.** One buffer covering four regions needs less stock than four
regional buffers covering one region each, because their bad weeks don't line
up. Roughly, you need the square root of the number of locations, not the
number itself — four regions pooled need about half the stock of four regions
separate.

![Three separate buffers need about 3 units of protection; one shared buffer needs about 1.7](img/pooling.png)

**Placement.** A litre of concentrate at the works costs a fraction of what the
same value costs as bottled product in a regional warehouse — it is worth less,
it takes less space, and it has not yet been committed to a specific pack size
and label. Holding the buffer *before* the value is added is cheaper per unit of
protection.

---

## The picture

![Today every location buffers for itself; with multi-echelon planning one buffer near the customer does the job](img/concept.png)

Same promise to the customer. In the case study, the safety stock falls from
€6.3M to €1.1M — and total inventory, including the stock held anyway between
deliveries, roughly halves.

---

## Inventory, cost or cash: you have to choose

"Optimise" always means *optimise for something*. The method is the same in
every case; only the price it puts on one unit of stock at each location
changes. That makes it a management decision, not a modelling detail:

| Goal | What it counts | Where the buffer tends to go | Typical reason to choose it |
|---|---|---|---|
| **Minimise inventory** | every unit the same, wherever it sits | one central buffer, where pooling is strongest | warehouse space is the bottleneck; the KPI is units or days of cover |
| **Minimise total cost** | cost of capital **plus** storage and handling at that site | away from expensive sites, such as a rented warehouse | a logistics P&L; site costs differ a lot |
| **Prioritise cash** | euros tied up on the balance sheet | upstream, before freight, duty and packaging add value | working-capital targets, a tight credit line, year-end |

Each goal wins on its own measure and gives something up on the other two. The
second tab of the [live app](https://nordbev-meio.streamlit.app) lets you switch
between them on a five-location network and watch the buffer move.

---

## Where the money comes from

Two places, and they are worth separating because only one of them is what the
vendors sell:

1. **Right-sizing.** Most companies' safety stock numbers were set years ago, by
   someone who has since left, against a service level nobody remembers
   agreeing. Recomputing them properly from measured demand and measured lead
   times releases money before any multi-echelon thinking happens at all.

2. **Re-placing.** Moving the buffer to where it is cheapest to hold and most
   effective at protecting the customer.

In the case study in this repository, compared at the *same* service level the
customer experiences today, step 1 released **€3.2M** and step 2 released a
further **€2.4M** — from €10.6M down to €7.4M, then to €5.0M.

![Where the money comes from: €3.2M from fixing the numbers, €2.4M from the network view](img/two_steps.png)

Note the ratio. **The unglamorous half is the bigger half.** If someone offers
you multi-echelon optimisation without first checking whether your existing
numbers are simply wrong, they are selling you the smaller share of the
opportunity at the higher price.

(Comparing at equal service matters. Run head-to-head as each policy actually
behaves, right-sizing looks like it releases only €1.5M — because it spends the
rest of its benefit on *raising* service from 98.8% to 99.5% rather than on
freeing cash. Same policy, same money; the comparison basis decides which one it
shows up as. Insist on equal-service comparisons, or you can be shown whichever
answer the vendor prefers.)

---

## The uncomfortable part

Multi-echelon optimisation does not reduce inventory for free. It reduces
inventory by **moving risk to where it is cheap to carry**, and that has a cost
that never appears on the balance sheet.

Concretely: the recommended policy in this case study misses about **6% of
internal delivery promises**. The plant tells the regional warehouse a truck
will arrive Tuesday; sometimes it arrives Wednesday. The customer never sees it,
because the regional buffer absorbs it. But the plant manager sees it, the
transport planner sees it, and the regional manager — whose measured on-time
number just got worse — sees it every week.

**This is the reason multi-echelon projects fail.** Not the mathematics. The
mathematics has been settled since the 1960s. They fail because a regional
manager measured on internal service will not accept a policy that makes their
number worse, whatever it does for the group's working capital.

If you are considering this, the question to settle *before* the analysis is:
**who is measured on what?** If internal on-time delivery is somebody's bonus,
the answer is going to be no, and you will find that out after you have paid for
the study.

---

## Two things that are usually said and are usually wrong

**"Push stock upstream — it's cheaper there."** Only if it can arrive in time.
In the network studied here, a regional stockout lasts about 1.3 days and
replenishment from the central warehouse takes 3.4 days. Central stock cannot
rescue a regional stockout; by the time it arrives the sale is gone. Upstream
stock protects against *upstream* problems — a supply failure, a production
outage — not against a demand spike at the customer. **The buffer that protects
the customer has to be within reach of the customer.**

**"More safety stock buys more service."** Only where there is already some. In
this network, today's setup cannot reach 99.5% service *at any cost*:

| Safety stock | Inventory | Service |
|---|---|---|
| as maintained | €10.6M | 98.80% |
| × 3 | €23.2M | 99.40% |
| × 5 | €35.8M | 99.4079% |
| × 8 | €54.7M | 99.4079% |
| × 12 | €79.9M | 99.4079% |

Look at the last three rows. The curve does not flatten out gradually — it
**stops dead**. The final €44M buys nothing whatsoever, not a rounding error's
worth.

The reason is that 36 of the 226 item/location records carry a safety stock of
zero, and twelve times zero is zero. Those records fail no matter what happens
elsewhere, and they cap the entire network. **Setting a buffer on those 36
records costs a few thousand euros and buys more service than €69M of extra
stock.**

The second point is the one worth carrying away. Before any optimisation, ask
what fraction of your items have no safety stock at all, and whether that was
ever a decision.

---

## Is this worth doing for you?

Reasonable indicators:

- **Three or more levels** between supplier and customer, with stock at each
- **Inventory above €5M**, or high enough that half of it matters
- Safety stock numbers **nobody can explain the origin of**
- Service problems that **more stock hasn't fixed** — a strong signal that the
  problem is placement or coverage, not quantity
- Bulky or low-value goods, where warehouse space costs more than the capital

Reasons to be sceptical:

- **Two levels only** — single-echelon done properly gets you most of the way
- **Tight capacity** — if the plant is full, the constraint is the plant, and no
  inventory model will find you money
- **Long lead times relative to demand variability** — changes the answer, and
  can reverse the placement conclusion
- **Internal service is somebody's KPI** — see above
- **A lot-size reduction programme already running** — the two interact, and
  doing both blind will hurt

---

## What a study like this actually involves

1. **Get the data out of the ERP and make it trustworthy.** Usually the longest
   step. In this case study eleven distinct defect classes had to be handled —
   duplicate movements, reversals, unit-of-measure inconsistencies, missing
   master data. This is not a formality; it is where wrong answers come from.
2. **Measure what is actually happening.** Real demand variability, real lead
   times from purchase order dates rather than the planning field, real service
   attainment.
3. **Establish the baseline honestly** — what today's policy costs and what it
   delivers, computed the same way as everything it will be compared against.
4. **Optimise**, and then
5. **Simulate it with an independent engine**, because an optimiser will always
   report that its own answer is excellent. If the simulation is built from the
   optimiser's own assumptions, it proves nothing.
6. **Hand over something a planner can act on** — a worklist of item, location,
   current value, new value — not a slide.

Step 5 is where this case study earned its most useful result: the textbook
multi-echelon optimisation was beaten, by about 23%, by a simpler policy. That
is not a fact any vendor demonstration will show you.

---

## Read on

- **[The case study](../README.md)** — this method applied end to end, with the
  numbers and the code
- **[Assumptions and limitations](assumptions_and_limitations.md)** — what the
  results depend on and where they would not transfer
- **[Data quality](data_quality.md)** — the eleven defect classes and how each
  was handled
- **[Glossary](glossary.md)** — every technical term in plain words

*Graves & Willems (2000), "Optimizing Strategic Safety Stock Placement in Supply
Chains", is the standard reference for the guaranteed-service formulation
discussed here.*

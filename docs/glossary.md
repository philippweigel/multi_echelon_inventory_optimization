# Glossary

*Every technical term used in this repository, in one or two plain sentences.
Ordered so that each entry only uses words explained above it.*

---

## The basics

**Inventory / stock.** Goods held somewhere in the network: raw material,
concentrate, finished bottles. It ties up cash and costs money to store.

**Safety stock (buffer).** The extra stock held on top of what you expect to
sell, so that a bad week — demand above forecast, a late delivery — does not
mean an empty shelf. This is what the whole study moves around.

**Cycle stock.** The stock you hold anyway because you order or produce in
batches. A plant that bottles two weeks' worth at once has, on average, a
week's worth sitting there. It was not bought as insurance, but it protects you
all the same — which is why some stages can safely hold no safety stock at
all.

**Lot size.** The batch size that creates cycle stock. Smaller lots mean less
cycle stock, and therefore less "free" protection.

**Lead time.** How long it takes from ordering to having the goods: production
time at a plant, transport time between sites, supplier delivery time.

**Echelon.** One level of the supply chain. Here: the concentrate works, the
bottling plants, and the regional distribution centres (DCs) are three
echelons.

**Stocking point / node.** One material at one location — for example, "Cola
1.5 L at DC Hannover". The case study has 226 of them.

---

## The two ways of planning

**Single-echelon planning.** Every location calculates its own safety stock as
if it were the only one in the network. This is the standard method in SAP and
in most companies.

**Multi-echelon inventory optimisation (MEIO).** One calculation for the whole
network at once. It decides, for every stocking point, whether to hold a buffer
there or to rely on the buffer of a neighbour — so that the customer is
protected once, not several times over.

**Decoupling point.** A stage that holds a buffer, so that problems upstream of
it do not reach the customer. MEIO is, in effect, the choice of where these
sit.

**Risk pooling.** One buffer that serves several locations needs less stock
than several separate buffers, because the bad days at different locations
rarely coincide. See the picture in the
[explainer](what_is_meio_en.md#what-multi-echelon-does-differently).

---

## Measuring service

**Service promise / customer service level.** The share of demand the business
has committed to serve straight from stock. In the case study: 99% at the DCs
that face the customer. Every scenario keeps this the same, so the savings are
never bought by serving customers worse.

**Cycle service level.** The probability of *not* running out during one
replenishment cycle. This is the number a safety-stock formula is set to.

**Fill rate.** The share of demand that was actually delivered from stock. This
is what the customer experiences, and it is what the simulation measures. The
two are related but not the same — a policy can be *designed* for 99% and
*deliver* 98.8%.

**Internal service.** How reliably one stage delivers to the next one inside
the company (plant to DC). Customers never see it, but planners and plant
managers do.

**Service time.** The delivery time one stage promises to the next one. "0
days" means "always from stock"; "5 days" means "I will produce or ship it
within 5 days, cover that time yourself". Choosing these promises is how the
optimiser decides where the buffer sits.

**Service ceiling.** The highest service a setup can reach, no matter how much
stock you add. In the case study it exists because 15 customer-facing records
had no safety stock at all.

---

## Money

**Capital employed / working capital tied up.** The value of the stock on the
balance sheet. This is the "cash" view.

**Holding cost.** What it costs per year to keep the stock: the cost of the
capital tied up, plus warehouse space, handling and write-offs. This is the
"cost" view. Cheap but bulky goods can be expensive to hold even though they
tie up little capital.

**Cost of capital.** The yearly return the money tied up in stock could earn
elsewhere — often the company's WACC or the interest on its credit line.

---

## Methods named in the study

**Guaranteed-service model (Graves & Willems).** The textbook MEIO algorithm.
Every stage must keep its promised service time with certainty. It finds good
*locations* for buffers but tends to over-protect, because it cannot express
"usually on time, and the next stage absorbs the rare miss".

**Simulation.** Re-playing a year of daily demand and deliveries many times
(here 64 times, with the same random days for every policy so the comparison is
fair) to measure what a policy really delivers, instead of trusting what the
formula claims.

**Syntetos-Boylan classes, ABC/XYZ.** Standard ways of sorting items: by how
regular or lumpy their demand is (smooth, erratic, intermittent, lumpy), by
value (A/B/C) and by how predictable they are (X/Y/Z).

---

## SAP fields mentioned

| Field | Meaning |
|---|---|
| `MARC-EISBE` | The safety stock maintained for a material at a plant. The worklist changes this field. |
| `MARC-PLIFZ` | The planned delivery time someone typed into the master data. |
| `EKET-EINDT` | The delivery date promised on a purchase order. |
| `MSEG` | Goods movements: what actually arrived or left, and when. |
| `MARC`, `MARA`, `EKKO`, `EKPO`, … | Standard SAP tables for plant data, material data and purchasing. |

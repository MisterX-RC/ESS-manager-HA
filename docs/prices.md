# Prices

The price source, the grid transport tariff, prices including taxes and the price forecast - what the plans count with when they buy and sell.

[← Back to the README](../README.md)

## Price source

Configure (page 1, **Price source**) offers three choices:

- **jeroen.nl** (the default for a new installation) - the day-ahead prices of
  the Dutch market per quarter, and the [price forecast](#price-forecast)
  after them. Nothing to install and no account. A price sensor is optional:
  a **backup** for a day jeroen.nl has no prices for.
- **Price sensor, with the price forecast and a backup of jeroen.nl** - the
  sensor's prices come first, see
  [Reserve for the price sensor](#reserve-for-the-price-sensor).
- **Price sensor only** - nothing is fetched. For other countries: jeroen.nl
  only has Dutch prices (at setup this is the default when Home Assistant is
  set to another country).

An existing installation keeps its price sensor as the source. When nothing was
ever chosen here and Home Assistant is set to the Netherlands, the forecast and
backup of jeroen.nl are **on by default** next to it (as of 2026.12.20).
**To opt out** choose **Price sensor only** and go through the pages to save:
nothing is fetched then, also after later updates.

**With jeroen.nl as the source** the prices are the **bare market prices**,
without VAT, energy tax or a fee - set those under
[Prices including taxes](#prices-including-taxes). When you switch from a price
sensor that includes VAT, check the amounts there and the transport tariff.

- Tomorrow's prices are looked for every 15 minutes from 13:00 until they're
  in, see [When it's fetched](#when-its-fetched).
- The known prices are stored: a short failure or a restart changes nothing.
- **The backup sensor** is converted to bare prices on the line between the two
  (see [Price forecast](#price-forecast)), which takes at least 6 hours of
  prices next to each other. If the two don't match, it isn't used. As soon as
  jeroen.nl has the day again, its prices come first again.
- The price card names the source under the chart, and says when the sensor
  stands in.

**When jeroen.nl gives no usable data for 12 hours** there's a notice in
Repairs, also with a price sensor as the source (see
[Problem notices](control.md#problem-notices)).

## Grid transport tariff

In the Netherlands grid transport is going to be charged per kWh, with a
tariff that depends on the month and the hour. It's paid on energy you
**buy**, not on energy you sell. ESS Manager therefore works with two
prices per 15-minute unit:

- **Sell price** = the price sensor's own price (the `all_price` attribute).
- **Buy price** = price + (transport tariff x factor for that unit) (the
  `all_buy_price` attribute).

Every buy decision uses the buy price: the low charge plan's window,
full-charge balancing's window, the negative price plan's trigger ("is
buying below the threshold?") and the spike plan's charge window. Every
sell decision uses the sell price: the high discharge plan, making room
before a negative price window, and the spike plan's discharge window. The
spike plan's gain is the day's highest sell price minus its lowest buy
price still ahead (a cheap quarter that's already past doesn't count,
unless the spike's charge has already run) divided by
the charge and discharge efficiency (so its
`day_min_price` is a buy price, `day_max_price` a sell price), and its
discharge price floor is that lowest buy price / the efficiencies plus the
margin. With prices including taxes (below) the buy prices are incl.

**The factors** (month x local hour) come with the integration in
`custom_components/ess_manager/transport_factors.json` - currently the draft
plan (winter: 0.5-0.7, 1.0 from 16:00 to 23:00; summer: 0.0 from 10:00 to
17:00, 0.3-0.7 otherwise). They're updated with the integration when the
plan changes; for a different table, fork the repository.

**The tariff** is the integration's own **Transport tariff** number entity
(on the ESS Manager device, default 0), in the same unit as your price
sensor and on the same basis (with or without VAT). At 0 the buy price is
the plain price and nothing changes; once the tariff is known, enter it
there. The Status sensor shows the value in use as `transport_tariff`.

## Prices including taxes

 The price sensor (e.g. Nordpool) gives the bare
market price; what you really pay per kWh also has the supplier's purchase
fee, the energy tax and VAT. Configure (page 1, **Prices including taxes**)
offers three choices:

- **No** (default) - the bare prices.
- **Enter them myself** - energy tax and purchase fee per kWh excl. VAT,
  and the VAT: incl = (price + purchase fee + energy tax) x (1 + VAT). The
  amounts are on your energy bill. Leave out the grid operator's fixed
  costs (a time-dependent grid tariff goes in the Transport tariff number).
- **Learn it from my supplier's price sensor** - any sensor whose state is
  the supplier's **current** price including taxes (EUR/kWh or ct/kWh, per
  quarter or per hour - e.g. the Zonneplan or Tibber integration's current
  tariff). Every quarter (minutes 5-12, so a sensor that changes a bit late
  isn't caught on the old price) its value is noted next to the bare price
  of that quarter, and the line incl = a x price + b is fitted to the last
  7 days. It's used once there's a day of quarters with at least 3 ct
  between the cheapest and dearest price and the line fits closely (with
  flat prices it waits); until then the prices stay bare. A supplier with
  hourly prices is compared per hour. A change of energy tax or fee (four
  quarters in a row more than 1 ct off the line) moves the line by itself.
  The learned quarters are stored apart (`ess_manager_<entry>_prices`), only
  when one is added.

**Counted as from 2027:** buying costs the price incl taxes (of price +
transport tariff, see "Grid transport tariff"), selling brings in the bare
price - as when net metering (salderen) ends in the Netherlands on
1 January 2027. Without prices incl taxes ("No") buying is price +
transport and selling the price.

The Status sensor carries `price_incl` (the way chosen, the line a / b, how
well it fits, how many quarters, or why it's still learning) and
`all_buy_price_incl`; the sell price is `all_price`.

**Every plan counts with them:** the low charge plan (which quarters to
buy, and whether taking the house from the grid now beats the battery
after its losses), the sale plan, full-charge balancing, Solar export and
the heat pump's buffer, and:

- **Negative price plan** - triggers when the **buy price incl** drops
  below your negative price threshold (with the line above: a bare price
  below about -0.11 gives a buy price incl below 0).
- **Spike plan** - the spike margin is the **real gain per kWh**: sell
  price in the peak minus buy price / (charge efficiency x discharge
  efficiency). A spike is only planned when that's above the margin; the
  top-up's price cap and the sale's price floor follow the same gain. The
  buy price is the cheapest one from now on: last night's low doesn't make
  a spike in the morning that would then charge at daytime prices.

## Price forecast

Day-ahead prices are known up to midnight, or the midnight after it once
they're published around 13:00. With jeroen.nl as the
[price source](#price-source), or next to the price sensor, ESS Manager also knows what is expected
after that: the price forecast of [jeroen.nl](https://jeroen.nl), for the
Dutch market, per quarter with a low and a high side (the band that 80 % of
the prices should fall in).

It's fetched from `https://jeroen.nl/mcp`, without an account; nothing about
your home is sent. The request does say that it comes from ESS Manager, which
version, and the link to this project (as of 2026.12.21), the same for every
installation of that version. When fetching fails the last forecast stays in
use until it's 30 hours old, then ESS Manager plans without it. The price
sensor has to give prices per quarter. Source of the prices: jeroen.nl, used
with permission; its [terms](https://jeroen.nl/api-voorwaarden) apply to what
you do with them yourself.

### When it's fetched

As of 2026.12.21 ESS Manager fetches when something new can be expected. One
answer has both the published prices and the forecast.

- **The forecast**: the times of day it's usually made are learned from the
  forecasts of the last 7 days (seen on at least 2 days, within half an hour;
  at most 3 times a day). From such a time on it's fetched every 15 minutes
  until the new one is in, for at most 2 hours.
- **Tomorrow's prices**: every 15 minutes from 13:00 until they're complete.
- **Otherwise every 3 hours**, for a forecast at another time than usual. Every
  hour in the first days, while no time is learned yet, and after a failure.
- **Without any price for now** to plan with: every 15 minutes.

Every installation starts up to 15 minutes later than these times, by an amount
of its own, so they don't all ask at once. A restart changes nothing. The
diagnostics show the learned times, what is waited for and the next fetch
(`price_forecast` > `schedule`).

### How it's used

**The same price as your price sensor** (when that's the source). The forecast is the bare market
price; your price sensor may include VAT or a fee. The source also gives
today's real prices: next to the price sensor's own prices of the same quarters
they give the line price sensor = a x source + b, and the forecast goes
through that line. It takes at least 6 hours of prices with 2 ct between the
cheapest and dearest; on a flat day the line from before stays. If the two don't follow each other the
forecast isn't used (`status` `mismatch`).

**Joined to the last known price.** The forecast is moved to the price of
the last known hour, and that shift fades out over the next day.

**What it's used for:**

- the [price card](cards.md) shows three days, the unknown part with the
  expected prices;
- the expected plan on the price card and the battery card, see below;
- its real prices are the reserve for the price sensor, see below;
- the battery and a car's "full by" wait when buying after the known prices
  is expected to be cheaper (see [Battery planning](battery-planning.md) and
  [Electric car](electric-car.md)).

Selling, the spike plan, full-charge balancing, the emergency reserve and
the minimum SOC only use real prices. The Status sensor's `price_forecast`
attribute shows the source, the status (`ready`, `learning`, `mismatch`, `too_old`,
`no_data`), the line and the expected prices.

### Reserve for the price sensor

With the price sensor as the source and jeroen.nl next to it: jeroen.nl has the
real day-ahead prices too, once they're published. A day
your price sensor has no prices for - tomorrow's haven't come in, or the
sensor is gone - comes from there, on the line to your price sensor's prices.
It comes with the price forecast, there's no setting for it.

- **The order**: the price sensor, then the prices stored from it, then the
  reserve. As soon as the sensor has the day it takes over.
- **Never an expected price**: only a day of which every quarter is published.
- **Only when the prices match**: ESS Manager has to have seen both next to
  each other (at least 6 hours of prices with 2 ct between the cheapest and
  dearest). When they don't match (`mismatch`) there's no reserve.
- The last answer is stored: it also works right after a restart.
- A price sensor with a price per hour has no reserve.

The price card names the source under the chart while it's in use; the Status
sensor's `price_source` attribute shows it (`source` / `tomorrow_source`
`reserve`). What else happens when the price sensor has no prices is in
[Control](control.md#problem-notices).

### Expected plan

After the known prices the cards show what the battery will probably do, to
the end of the day after tomorrow: **charging** and the **house from the
grid**. It's a draft, made once a quarter by the same planner on the expected
prices, on top of the finished real plan. It comes with the price forecast,
there's no setting for it.

- **Nothing is steered with it.** The real plan is made first and doesn't know
  it; once the real prices are in, the real plan takes its place.
- **In whole hours**: an hour counts when at least half of it is planned. The
  expected prices aren't precise enough for quarters.
- **No sales and no price spikes**: those depend on exact prices too much.
- It moves with the price, solar and usage forecasts, so expect it to change,
  the day after tomorrow most.

The Status sensor's `concept_plan` attribute has the blocks (with the energy
and the average expected price) and the battery level. The diagnostics'
`concept_log` keeps 60 days, 24 characters per day (`c` charge, `g` house from
the grid, `-` neither): `d2` and `d1` are the last draft two days and one day
before, `real` the last real plan before the day began.

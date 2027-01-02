# Changelog

Every push to this repo gets a new version in
`custom_components/ess_manager/manifest.json` and an entry here - this is
what lets HACS reliably tell installed instances an update exists, since
`sync-and-push.command` publishes a matching GitHub Release (tag
`v<version>`) automatically as the last step of every push
- a plain git tag on its own isn't enough for HACS to notice.

Versions are **year.month.release**, like Home Assistant's own (as of
2026.10.0): the year and month the release is made, then a number counting
the releases in that month from 0 - `2026.10.0`, `2026.10.1`, ...,
`2026.11.0`. A pre-release has the number of the
version it's going to be with `-b1`, `-b2`, ... behind it. Up to 0.5.13
versions went up by 0.0.1 per release.

## [2027.1.1-b1] - 2027-01-02

Pre-release. For daily use there's 2027.1.0.

- Everything of 2027.1.0, next to the capacity test and the dynamic speeds.

## [2027.1.0] - 2027-01-02

### Added
- **A notice when the inverter's sensors don't match the battery**: not all inverters chosen at
  AC-in and AC-out (three phases), another sensor than the battery's power, or a reversed
  direction. Checked once a day, after noon, on the charging and discharging of the night.

### Changed
- **"A sensor doesn't measure power" also looks at the kind of sensor.** The energy in a battery
  set up in kW passed, because only the unit counted. Such a sensor isn't used either, and can't
  be picked anymore. If yours does measure power, set its device class to power.

## [2027.1.0-b4] - 2026-12-31

**This is the last release of this year. Happy New Year! 🎆**

Pre-release. For daily use there's 2026.12.45.

- Everything of 2026.12.45, next to the capacity test and the dynamic speeds.

## [2026.12.45] - 2026-12-31

**This is the last release of this year. Happy New Year! 🎆**

### Added
- **How long balancing the cells takes** is kept from now on, when full-charge balancing is on:
  from the moment the battery reaches the full-charge voltage until the cells are balanced, with
  the difference between the cells every 15 minutes. Also whether it got there or the waiting time
  was over. It's in the diagnostics, for the last 60 times.

## [2027.1.0-b3] - 2026-12-31

Pre-release. For daily use there's 2026.12.44.

### Changed
- **Try missing powers: several in one charge or sale.** It was one per charge or sale, half an
  hour long. Now every missing power that fits gets its half hour, the ones a dynamic speed can't
  be chosen without first. Each still only in the dark, within the night limit, ready in time and
  for at most 5 cents; what doesn't fit waits for the next one. A charge with several of them
  takes longer.
- **A measured power stays measured.** A power that hadn't been used for 45 nights was learned
  again. Now its last measurement counts until there's a newer one. Choosing other sensors still
  starts it again.

## [2027.1.0-b2] - 2026-12-31

Pre-release. For daily use there's 2026.12.44.

- Everything of 2026.12.44, next to the capacity test and the dynamic speeds.

## [2026.12.44] - 2026-12-31

### Changed
- **Shared diagnostics without gaps.** When a diagnosis can't be sent, ESS Manager holds on to
  what the battery did, the plan check, the changed plans and the prices since the last one that
  arrived, for at most 7 days. It all goes along with the next one, and after that it's 24 hours
  again. Nothing changes when sharing is off, and the status card keeps showing the last 24 hours.

## [2027.1.0-b1] - 2026-12-31

Pre-release. For daily use there's 2026.12.43.

- Everything of 2026.12.43, next to the capacity test and the dynamic speeds.
- **New numbering**: a pre-release now has the number of the normal version it's
  going to be, with `-b1`, `-b2`, ... behind it.

## [2026.12.43] - 2026-12-31

### Fixed
- **A sensor that doesn't measure power isn't used as one any more.** With, say, the energy in
  the battery (kWh) picked as the battery's power, 14.8 kWh was read as 14.8 W: the Status card
  then said the inverter didn't cooperate while the battery was charging fine.
  - Configure now says so under the field, for every setting that asks for a power: battery,
    grid, AC in and AC out, charger and heat pump.
  - Was it already picked? Then a notice in **Settings > Repairs** names the sensor and its unit.
  - A sensor without a unit still counts as W.

## [2026.12.42] - 2026-12-31

Pre-release. For daily use there's 2026.12.24.11.

- **The efficiency is measured per kW** instead of in steps of 2 or 3 kW (wider
  steps above 6 kW). What was measured up to now can't be split, so it's worked
  out again from the days Home Assistant still has the 5 minute statistics of,
  about 10 by default. The chart has fewer days for a while.
- Dynamic charging and discharging start once a slow, a middle and a high power
  are measured. The powers in between are filled in after that, the largest gap
  first.
- **Learn up to** (under Upkeep): your set speed, or the system's maximum (the
  battery's highest speeds in the options). With the maximum a trial can go
  above your set speed for half an hour, within the night limit and not while
  the car charges, so only choose it when your grid connection can take it. The
  dynamic speeds still never go above the set speed.
- A power that gave no measurement after three trials rests for a month.

## [2026.12.41] - 2026-12-31

Pre-release, next to 2026.12.40: Dynamic charging and Dynamic discharging can be
switched on right away. While powers are still missing the set speed is used and
the settings screen says which ones; once they're measured it starts by itself.
For daily use there's 2026.12.24.11.

## [2026.12.40] - 2026-12-31

Pre-release: new things that build on the measured efficiency of the inverters,
to be tried out next to the capacity test. For daily use there's 2026.12.24.11.
Everything here is off until you switch it on, on the settings screen of the
status card. It needs the AC-in and battery power sensors of the measurement.

- **Use the measured efficiency.** Once the inverters are measured on 7 days and
  the battery's own efficiency is known, there's a button under Upkeep that puts
  the measured percentages in the settings. Nothing changes until you press it.
- **Dynamic charging and dynamic discharging** (under Power). A normal charge, or
  a sale of surplus, then takes the speed that's cheapest: slower loses less in
  the inverter, but takes more quarters, which can be dearer. The speeds you've
  set are the highest. Possible once three powers are measured, up to your own
  speed; a difference of less than 1 % counts as none. The night limit stays,
  and the full charge, spike and negative price plans keep their own speed.
- **Try missing powers** (under Upkeep). Half an hour of a planned charge or sale
  then goes at a power that isn't measured yet, so the chart gets complete by
  itself: only in the dark, slower than the set speed, ready in time, and only
  when moving that energy costs at most 0.05.
- New action `ess_manager.adopt_efficiency` (the button; for administrators) and
  three switches: Dynamic charge speed, Dynamic discharge speed and Measure
  missing powers.

## [2026.12.39] - 2026-12-30

Pre-release: everything of 2026.12.24.11 (a predicted charging session only
counts after you take it over) together with the capacity test, which is still
being tried out. For daily use there's 2026.12.24.11.

## [2026.12.38] - 2026-12-30

Pre-release: everything of 2026.12.24.10 (the diagnostics keep what was decided
over a restart) together with the capacity test, which is still being tried out.
For daily use there's 2026.12.24.10.

## [2026.12.37] - 2026-12-30

Pre-release: everything of 2026.12.24.9 (no false alarm about the setpoint while
the house runs from the grid) together with the capacity test, which is still
being tried out. For daily use there's 2026.12.24.9.

The action `ess_manager.share_history` of 2026.12.35 is gone again, see
2026.12.36.

## [2026.12.36] - 2026-12-30

Pre-release: everything of 2026.12.24.8 together with the capacity test, which is
still being tried out. For daily use there's 2026.12.24.8.

### Removed
- The action `ess_manager.share_history` of 2026.12.35: it was there for once.
  Sharing the diagnostics itself stays as it is.

## [2026.12.35] - 2026-12-30

Pre-release: everything of 2026.12.24.8 together with the capacity test, and one
thing for once. For daily use there's 2026.12.24.8.

### Added
- **The whole energy history to the maker's server, once** and only by hand: the
  action `ess_manager.share_history` (admins, with Share diagnostics on and
  approved) sends everything the Energy dashboard's meters ever measured per
  hour, and the costs per day. Nothing of it goes by itself, and it goes away
  again in a later version.

## [2026.12.34] - 2026-12-30

Pre-release: everything of 2026.12.24.8 (sharing the diagnostics is now in the
normal version too, and has a **Share now** button) together with the capacity
test, which is still being tried out. For daily use there's 2026.12.24.8.

## [2026.12.33] - 2026-12-30

Pre-release: everything of 2026.12.24.7 (the check mark's popup also lists the
charge or sale going on now) together with the capacity test and sharing the
diagnostics, which are still being tried out. For daily use there's 2026.12.24.7.

### Changed
- **Share diagnostics: every night instead of in the afternoon** (between 00:30
  and 05:00), so yesterday is complete in it. The text on the card says better
  what it does.
- **Share diagnostics: the energy per hour goes along** - bought, sold, solar,
  into and out of the battery and the battery level, from the meters of the Energy
  dashboard. The first time of the past year, right after the update when sharing
  is already on; after that of the last days.

## [2026.12.32] - 2026-12-30

Pre-release: everything of 2026.12.24.6 together with the capacity test and the
new sharing of the diagnostics, which are both still being tried out. For daily
use there's 2026.12.24.6.

### Added
- **Share diagnostics** (off by default): ESS Manager can send its diagnostics to
  the maker by itself, once a day. On the status card under Settings > Upkeep, or
  the switch on the device page. After switching it on you get a control code;
  only when the maker has compared it with you and approved is anything sent but
  the installation's name and version. It's the same file as Download
  diagnostics, sealed for the maker's server and signed with a key that stays in
  your house. One way only: the server can't read or control anything in your
  Home Assistant. More, also about what's in it:
  [Sharing the diagnostics](docs/control.md#sharing-the-diagnostics).

## [2026.12.31] - 2026-12-29

Pre-release: everything of 2026.12.24.6 (the battery's own efficiency also with
less than 90 days of history) together with the capacity test, which is still
being tried out. For daily use there's 2026.12.24.6.

## [2026.12.30] - 2026-12-29

Pre-release: everything of 2026.12.24.5 (the efficiency measurement uses daylight
too, with a switch for DC solar panels) together with the capacity test, which is
still being tried out. For daily use there's 2026.12.24.5.

## [2026.12.29] - 2026-12-29

Pre-release: everything of 2026.12.24.4 (the measured efficiency of the inverters
and the battery, as a chart in the settings screen) together with the capacity
test, which is still being tried out. For daily use there's 2026.12.24.4.

## [2026.12.28] - 2026-12-29

Pre-release: everything of 2026.12.24.3 (the orange triangle now comes from
15 % below the setpoint, with the grid power sensor) together with the capacity
test, which is still being tried out. For daily use there's 2026.12.24.3.

## [2026.12.27] - 2026-12-29

Pre-release: everything of 2026.12.24.2 (how long ESS Manager keeps Home
Assistant's main loop busy, in the diagnostics as `coordinator.loop_timing`)
together with the capacity test, which is still being tried out. For daily use
there's 2026.12.24.2.

## [2026.12.26] - 2026-12-29

Pre-release: everything of 2026.12.24.1 (the check mark or triangle that shows
whether the inverter followed the plan, and the optional grid power sensor)
together with the capacity test of 2026.12.25, which is still being tried out.
For daily use there's 2026.12.24.1.

### Changed
- The plan check leaves the capacity test alone: what the test does isn't a
  problem of the inverter, nor a change of the plan.

## [2026.12.25] - 2026-12-28

### Added
- **A yearly capacity test (off by default).** Batteries age, but a battery
  monitor such as Victron's SmartShunt keeps counting with the capacity it was
  set to: 0 % then no longer means empty. Once a calendar year ESS Manager can
  sell the battery empty at a steady pace on a sunny day and measure at which
  percentage it's really empty.
  - It only happens on a day that suits: the sun fills the battery up again the
    same day, no reserve is needed, the price is good enough and the battery was
    full shortly before. It **always asks first**, on the card and on the phone,
    and checks everything again right before it starts.
  - It stops on the lowest cell voltage you set, well above where the battery
    cuts off. It also stops when a sensor or the control drops out.
  - Afterwards ESS Manager counts with the real capacity by itself. It never
    writes anything to the battery monitor; if you change that yourself, a
    button on the card tells ESS Manager.
  - Switch it on in the settings screen, tab **Upkeep**. It needs a sensor for
    the lowest cell voltage and one for the battery's power, and ESS Manager
    has to send the setpoint itself. See
    [Capacity test](docs/battery-planning.md#capacity-test).

### Changed
- The Battery capacity setting goes in steps of 0.1 kWh (was 0.5).
## [2026.12.24.11] - 2026-12-30

### Changed
- **IMPORTANT for the electric car: a predicted charging session only counts after
  you take it over.** Up to now predictions were in the planning by themselves. They
  are proposals now, on top of the electric car card, with **Take over** and
  **Decline**. As long as you don't choose, nothing is bought for that session
  and the battery isn't kept for it. After this update every prediction you hadn't
  edited or switched off waits for your choice.
  - Plugging in the car while a proposal is open takes it over, as before, with the
    question on your phone whether it's right.
  - Declining is for that one day; the same day next week can bring a new proposal.
  - A session you took over stays as it was, also when the history changes.
  - The question on your phone at 09:00 also asks about a proposal for that day: Yes takes it
    over, No declines it.

## [2026.12.24.10] - 2026-12-30

### Fixed
- **The diagnostics lost what ESS Manager did before a restart of Home Assistant.**
  The decisions of the last 24 hours were only kept in memory. They are kept over
  a restart or an update now, with the time it was down as `stopped`. After a power
  cut the last five minutes can be missing. The decision that was going on 24 hours
  ago is in the list too, however old it is.

## [2026.12.24.9] - 2026-12-30

### Fixed
- **No more false "the inverter didn't follow" while the house runs from the
  grid**: when the setpoint readback stayed on the value of the charge before it,
  the status card showed the orange triangle although the battery was resting as
  planned. Now the battery power is looked at too: resting, or only taking what
  the sun has left, is fine. A charge or sale that really goes on is still
  reported. Without a battery power sensor nothing changes.

## [2026.12.24.8] - 2026-12-30

### Added
- **Share diagnostics** (off by default): ESS Manager can send its diagnostics to
  the maker by itself, every night between 00:30 and 05:00, to improve the
  software. On the status card under Settings > Upkeep (admins), or the switch on
  the device page. After switching it on you get a control code; only when the
  maker has compared it with you and approved is anything sent but the
  installation's name and version.
  - **Share now**, under the switch once you're connected, sends them at once.
  - What goes along is the file of Download diagnostics, and per hour what you
    bought, sold, generated and put into and took out of the battery - the first
    time of the past year.
  - It's sealed for the maker's server and signed with a key that stays in your
    house. One way only: there's no lasting connection, and the server can't read
    or control anything in your Home Assistant.
  - More, also about what's in it:
    [Sharing the diagnostics](docs/control.md#sharing-the-diagnostics).

## [2026.12.24.7] - 2026-12-30

### Fixed
- **The green check mark said nothing was charged or sold during a charge.** The
  popup only listed charges and sales that were done. The one going on now is
  listed too, with how far the battery is. The check itself did look at it.

## [2026.12.24.6] - 2026-12-29

### Fixed
- **The battery's own efficiency was missing** ("The battery level has too little
  history") when its meters have less than 90 days of history. They often began
  somewhere during a day, and the battery level was only looked for right after
  that day's midnight. Now it counts from the first to the last day with a known
  battery level. It's worked out again by itself after the update.

## [2026.12.24.5] - 2026-12-29

### Changed
- **The efficiency measurement uses daylight too.** Solar panels on their own AC
  inverter go through the same sum of AC-in, AC-out and the battery, so the
  hours with sun now count as well: more measurements, over more powers. The days
  Home Assistant still has are worked out again by themselves.
  - Are there **DC solar panels (MPPT)** connected to the battery, switch that on in
    Configure, under the AC-in and AC-out sensors. Then only the hours it's dark
    count, as before.
  - When the outcome by day clearly differs from that in the dark, only the dark
    is used and the card asks about DC solar panels.

## [2026.12.24.4] - 2026-12-29

### Added
- **The real efficiency, in a chart (optional).** In Configure, on the page with
  the battery's power, pick the inverters' own AC-in and AC-out power sensors -
  one per inverter or phase, ESS Manager adds them up. The settings screen on the
  status card then shows under **Upkeep** the inverters' efficiency per power, for
  charging and discharging.
  - It's worked out once a day from the past night; the first time from all
    nights Home Assistant still has.
  - Under it the battery's own efficiency, from the Energy dashboard's battery
    meters over the last 90 days, and both together next to what you've set.
  - Nothing in the planning changes. The details are in the diagnostics. See
    [Setup](docs/setup.md).

### Changed
- In Configure it's clearer that **Total grid power** is the grid meter the
  inverter steers on for the grid setpoint, not an inverter's own meter.

## [2026.12.24.3] - 2026-12-29

### Changed
- **The plan check is stricter with the grid power sensor.** The orange triangle
  now comes when the power at the grid stays more than 15 % (and at least 300 W)
  below the setpoint for 10 minutes during a charge or sale - it was half. Not
  when the battery is already at its own maximum speed, or nearly full or empty.
  Without the grid power sensor nothing changes.
- When it did charge or sell, only with less power, the popup says so: "Charged
  less than asked".

## [2026.12.24.2] - 2026-12-29

### Added
- **How long ESS Manager keeps Home Assistant's main loop busy** is in the
  diagnostics: `coordinator.loop_timing`, for the cycles, updating the entities
  and the fast loop, with the longest stretch in one go since the start.
  `cycle_timing` is the total, which is mostly waiting for the database and the
  worker threads. Nothing changes in how it plans or controls.

Coming from 2026.12.23? Then these are new too: the check mark or triangle on
the status card that shows whether the inverter followed the plan
(2026.12.24.1), and the **Settings** button on that card for administrators
(2026.12.24).

## [2026.12.24.1] - 2026-12-29

### Added
- **Did the inverter do what the plan asked?** Next to the status on the status
  card there's now a green check mark, or an orange triangle when the inverter
  didn't cooperate - it didn't take over the setpoint, or the battery stopped
  charging or selling while it was asked to.
  - Tap it to see what happened: the power asked, the real power and the battery
    level. **Got it** turns the triangle back into a check mark; a problem that's
    over disappears by itself after a day.
  - It also lists when **the plan itself changed**, e.g. "Charge to 40 % instead
    of 80 % - because of new prices". So a change of plan can be told apart from
    an inverter that didn't follow.
  - It only counts when it's large and lasts 10 minutes, and not with a (nearly)
    full or empty battery. Without anything to check it with, or with Automatic
    control off, there's no icon.
- **Total grid power sensor (optional)**, in Configure on the page with the
  battery's power. With it the check compares the real power at the grid
  connection with the setpoint, so a charging car isn't mistaken for an inverter
  that doesn't follow.
- What was asked and measured per minute is in the diagnostics.

This release also brings what 2026.12.24 had as a pre-release: **the settings on
the status card** - for administrators, behind the **Settings** button.

## [2026.12.24] - 2026-12-28

### Added
- **The settings on the status card.** The **Settings** button now turns the
  card into a settings screen with four tabs - Battery, Power, Prices and
  Upkeep - instead of opening the long list on the device page. Change a value
  with - and +, or tap the number to type it; it's saved right away. Settings
  of a plan that's switched off are left out. **Integration** at the top still
  opens the device page. Only admins see the button and the settings screen;
  the card itself is there for everyone.

### Changed
- On that screen the settings have names that say what they do, e.g. **Buy
  below** (Minimum SOC, solar deficit), **Sell above** (Maximum SOC) and
  **Always keep** (Minimum SOC, solar surplus). The entities keep their names,
  so automations and dashboards aren't affected - see the
  [list](docs/cards.md#the-settings-screen).

## [2026.12.23] - 2026-12-28

### Changed
- **Battery card: a calmer chart.** The labels at the planned moments and the
  words "planning horizon" are gone: the line's colours, the dashed columns and
  the brighter stretch already show them, and the status card lists the plans.
  Tap the chart for the times; it now has the charges and sales as well. The
  names of the buy limit and the emergency reserve are at the right edge.
- **Price card: the labels above the columns are gone too.** The colours, the
  lines under the bars and the legend stay; tap a quarter for what's planned in
  it, now with the house from the grid and the expected solar export as well.

## [2026.12.22] - 2026-12-28

### Added
- **A notice on the phone when the car charges too slowly to be done in time**
  ("full by", Victron charger or zappi): when it takes clearly less than asked,
  also at the full current, or takes nothing at all for 15 minutes. Once per
  plan, with how far it gets and what to check. The card shows it as well.

### Changed
- **The car's plan counts with what the car really takes**, measured per 15
  minutes: a slow car is given a higher current early in the night instead of
  bit by bit, and the end time on the card is the real one. Until now the plan
  kept counting with the full power of the current.
- **Emergency reserve: a sale at a price spike or before negative prices leaves
  what each hour asks for**, like the sale of a surplus already did. Until now
  it left the highest reserve of the next 24 hours or more, so on the morning of
  a sunny day the battery kept a whole night's reserve instead of making room.
  In the evening and in winter nothing changes; the minimum SOC, the Spike
  minimum SOC and the Safety buffer stay as they are.
- The diagnostics have the car's charge: per 15 minutes what was asked and
  taken, the charger's mode and status, and the time it had to be done.

## [2026.12.21] - 2026-12-26

### Changed
- **The prices and forecast of jeroen.nl are fetched when something new can be
  expected**, instead of every hour: less often, and
  new ones are usually in sooner.
  - The times the forecast is usually made are learned from the last 7 days.
    From such a time on every 15 minutes until the new one is in, for at most
    2 hours.
  - Tomorrow's prices: every 15 minutes from 13:00 until they're complete.
  - Otherwise every 3 hours; every hour while no time is learned yet or after
    a failure, and every 15 minutes without any price for now.
  - Each installation starts up to 15 minutes later, by an amount of its own.
  - The diagnostics show the learned times and the next fetch. No new setting.
- **ESS Manager says who it is when it fetches from jeroen.nl** (User-Agent
  `ESS-Manager/<version>` with the link to this project), at the request of
  jeroen.nl. It's the same for every installation of a version; nothing about
  your home is sent.
- An answer of jeroen.nl may take 60 seconds instead of 30. Fetching is in the
  background and never holds up the planning.

## [2026.12.20] - 2026-12-26

### OPT-OUT: the price forecast of jeroen.nl is now on by default
**This update switches it on by itself** when Home Assistant is set to the
Netherlands and you never chose anything for it. What that means:

- Home Assistant fetches the prices of jeroen.nl from the internet once an
  hour. Nothing about your home is sent.
- **The battery (and a car's "full by") can be planned differently**: it waits
  when a cheaper moment is expected after the known prices.
- Your price sensor stays the price source. The expected prices, the expected
  plan and a backup for missing prices come with it.

**Don't want this?** Settings > Devices & services > ESS Manager > Configure,
page 1, **Price source**: choose **Price sensor only** and go through the
pages to save. It stays off after that, also with later updates.

Nothing changes when "Price forecast" was saved before, on "No" or on
"jeroen.nl" (it's saved whenever you went through Configure on 2026.12.16 or
later), or when Home Assistant is set to another country or none.

*Nederlands: deze update zet de prijsvoorspelling van jeroen.nl vanzelf aan als
je er nooit iets over koos. Uitzetten: Configureren, pagina 1, **Prijsbron**:
kies **Price sensor only** en doorloop de pagina's om het op te slaan.*

### Added
- **jeroen.nl as the price source**, the default for a new installation: the
  day-ahead prices of the Dutch market and the expected prices after them,
  without a price integration. A price sensor (e.g. Nordpool) is optional
  then: a backup for a day jeroen.nl has no prices for.
  - The prices are the bare market prices. A backup sensor that includes VAT
    or a fee is converted to them; the two are compared while both have
    prices.
  - **Existing installations keep their price sensor as the source.** Switch
    in Configure > page 1, **Price source**: jeroen.nl, the price sensor with
    the forecast and backup of jeroen.nl (what "Price forecast: jeroen.nl"
    was; now the default when nothing was chosen, see above), or the price
    sensor only.
  - Home Assistant set to another country than the Netherlands: the price
    sensor stays the default at setup.
- **A notice in Repairs after 12 hours without usable data from jeroen.nl**,
  with since when and what went wrong; it goes away by itself. Also when
  jeroen.nl answers with something that can't be read (until now that wasn't
  noticed; the last good answer stays in use now) or its forecast isn't renewed.
- **Planning paused - no electricity prices**: the notice after 15 minutes
  when jeroen.nl is the source and nothing has a price for now. It's then
  fetched every 15 minutes instead of every hour.

## [2026.12.19] - 2026-12-25

### Added
- **A reserve for the price sensor**: with the price forecast on, a day the
  price sensor has no prices for comes from jeroen.nl's **real, published**
  prices. So planning goes on when the price integration misses tomorrow's
  prices, or is gone for longer than the stored prices reach (until now
  planning stopped then). No new setting.
  - The order: the price sensor, the prices stored from it, jeroen.nl. The
    sensor takes over again as soon as it has them, and the integration behind
    it is still reloaded.
  - Never an expected price, only days that are published completely, and only
    when jeroen.nl's prices match the price sensor's own.
  - The price card says it under the chart ("Tomorrow's prices from
    jeroen.nl"), and the Status sensor's `price_source` attribute has
    `reserve`. A new notice in Repairs (*Planning without the price sensor*)
    takes the place of *Planning on stored prices* when the reserve is there.

## [2026.12.18] - 2026-12-25

### Added
- **Expected plan (draft) after the known prices**, with the price forecast
  on: when the battery will probably charge and when the house will probably
  run from the grid, to the end of the day after tomorrow. The same planner
  works it out on the expected prices, on top of the finished real plan.
  - **Price card**: dashed, faint blocks in whole hours ("Expected charge
    00:00"). **Battery card**: the same hours as dashed columns, and from the
    end of the known prices the battery level with the draft plan as a dashed
    line.
  - **Only shown**: nothing is steered with it and the real plan doesn't know
    it. The real plan takes its place once the prices are in. No sales and no
    price spikes in it - those depend on exact prices too much.
  - Per day the draft is kept next to what was really planned (60 days, in the
    diagnostics as `concept_log`), to see how often it was right. The Status
    sensor's `concept_plan` attribute has the blocks. No new setting.

### Changed
- **README**: the price card's screenshot shows the expected plan.

## [2026.12.17] - 2026-12-25

### Changed
- **README**: the price card's screenshot and text now show the price
  forecast and the third day. Nothing changes in how it works.

## [2026.12.16] - 2026-12-25

### Added
- **Price forecast of [jeroen.nl](https://jeroen.nl)** (Configure > page 1,
  default off): the expected prices after the known ones, with the band
  they're likely to be in. ESS Manager fetches it itself, once an hour,
  without an account (see [Prices](docs/prices.md#price-forecast)). Whether
  your price sensor includes VAT or a fee is worked out from the prices both
  know.
  - **Price card: three days instead of two** - what isn't published yet shows
    the expected price as light bars with a dashed top and the band around it;
    a real price takes its place as soon as it's in.
  - **Waiting for a cheaper moment**: what buying later is expected to cost
    takes the place of the last week's reference price, for the battery and
    for a car's "full by" after the known prices. What's needed after the
    known prices waits when it's expected to be cheaper then; a dear forecast
    never makes the battery buy more now. Selling, spikes, the emergency
    reserve and the minimum SOC don't use the forecast.
  - The last 60 forecasts are kept (and in the diagnostics), to check how good
    they were.

  Without it nothing changes.
- **Categories in the manifest**, so people can find the integration by what
  it does: solar and batteries, EV charging, and heat pumps. Nothing changes
  in how it works.

## [2026.12.15] - 2026-12-24

### Changed
- **Battery card: the buy limit is a line of its own.** The minimum SOC in
  use (deficit or surplus) is now a blue line with its label, from now to the
  planning horizon, instead of a faint "min" at the edge; a blue ring marks
  where the battery would go below it without plans. Also in the tap values.
- **Battery card: the emergency reserve only stands out when it matters.** A
  thin dashed line while the battery stays well above it; the hours the
  planned level comes within 5 % of it (or below) are filled orange, as far
  as the prices are known.

## [2026.12.14] - 2026-12-24

### Added
- **Emergency reserve** (number, in hours, default **12**, 0 = off): the
  battery keeps enough for the house's base load during that many hours of
  power cut - also in solar surplus, where the minimum SOC can be close to 0.
  It only counts where the battery would really run out: per forecast hour
  the floor is the lowest of base load x hours and what the house still takes
  out of the battery over those hours (usage minus solar). With the sun about
  to take over it's small, on a winter night it's the full amount. The low
  charge plan buys up to it before the battery gets there, and spike, normal
  and negative price sales - and a car charging from the house battery - stop
  at it (the Safety buffer doesn't come on top for a sale). Found below it - switched on, after a power cut - the battery
  holds its level with the house from the grid (when that's on) and refills
  in the cheapest quarters of the next 12 hours.
- **Base load** (sensor, kW): what the house always uses, from the same
  statistics as the usage forecast (so without a heat pump or car with its own
  meter): the lowest three hours in a row per day, the median over 14 days.
  The reserve counts with the *normal* level, the lowest 14 days of the weeks
  behind it, so a heater that runs day and night for a while doesn't raise it.
  Attributes: that level, what runs on top of it now, the reserve in kWh and
  how many hours the battery lasts at base load. Until 3 days are measured,
  or without usage statistics, there's no reserve.
- **Battery card**: the reserve as an orange band with a dashed edge, over
  the days it changes with the sun; tap the chart for the % and kWh.

### Changed
- The "battery below its minimum" notice also looks at the reserve.

## [2026.12.13] - 2026-12-21

### Fixed
- **Floor control no longer drops out of Full by itself after three weeks.**
  The response check (how well the heat pump followed the target power in
  the return setpoint stage) was recomputed every hour over the last 21
  days of records, Full hours included. In Full the target power is the
  plan, often below what the compressor can run at, so every Full hour
  looked about 35 % off; once the last return setpoint stage hours left the
  21 days the check failed and the thermostat switched the heat pump again
  (long runs until its own off point). Now only return setpoint stage hours
  count (not while the safety net has the thermostat switch), and once
  passed the check stays passed until floor control is set to *watch* -
  over restarts, updates and a lower stage for a while. Installations
  already in Full count as passed from their Full hours. Diagnostics:
  `response.passed`.

## [2026.12.12] - 2026-12-12

### Changed
- **EV card: a predicted session is called "predicted".** The chip of a
  session predicted from the plug-in log said "average" (a leftover from
  when predictions were an average per start hour); it now says
  "predicted", and the button that drops an edit is "Back to prediction".
  Same for the description of the `ev_session_remove` action.

## [2026.12.11] - 2026-12-11

### Added
- **The price integration is also reloaded when tomorrow's prices don't
  come.** Today's prices fine but tomorrow's still missing at 15:00 (they
  normally come out around 13:00): the integration behind the price sensor
  is reloaded then and every hour while they stay missing, until midnight.
  Not before 15:00 and without a notice - planning goes on with today's
  prices. Diagnostics: `tomorrow_attempts` and `tomorrow_last_at` in
  `price_reload`.

### Changed
- **Floor control's own correction reacts less to a single odd day.** The
  correction still takes half of the day's mean room error, but one day
  can move it at most 0.05 °C (it was the whole half, up to 0.3). A day
  with heat right under the room sensor (ironing, a full room) no longer
  makes the next days aim noticeably lower; an error that stays is taken
  off about as fast as before. Replayed on three weeks of data: as good or
  slightly better in the band, with and without such days and with a house
  that loses more heat than its model.

## [2026.12.10] - 2026-12-06

### Added
- **A temporary heat pump temperature** for a holiday or a power cut: the
  actions `ess_manager.heat_pump_override` (`temperature`, optional
  `until`) and `ess_manager.heat_pump_override_end`. Both the day and the
  night temperature become that temperature at once - the thermostat is
  set straight away and the buffer plan pauses - until it is ended; the
  day/night numbers stay as they are and count again afterwards. It
  survives a restart and ends when steering is switched off. With `until`
  (when the room should be back at the normal temperature) and floor
  control, ESS Manager works out every hour how long the floor-and-room
  model takes to warm the house back up at the power the heat pump really
  gives (the median of its complete running hours without hot water) under
  the weather forecast, and ends the override 1.5 times that long before
  `until`; without floor control it ends at `until`. The heat pump card
  shows the temperature and until when or from when it warms up. Needs
  heat pump steering on.

### Changed
- **Floor control waits for the room after a change of the wanted
  temperature.** After a change of 0.3 °C or more (a day/night switch, a
  temporary temperature, a change by hand) the room needs hours, cooling
  down days, to follow. Until it is within 0.2 °C of the new temperature -
  at the latest at the time the plan first saw it there plus half the time
  that took, at least 3 hours - the target's own correction leaves those
  hours out and the safety net doesn't count, so lowering the temperature
  no longer teaches the correction to aim lower or hands the heat pump
  back to the thermostat for days. A house the model is wrong about still
  comes back under both after that time. Days without such a change work
  exactly as before. Diagnostics: `transition`, `stable_target_c` and
  `day_change_h` in the floor's `rc`.

## [2026.12.9] - 2026-12-05

### Changed
- **The plan no longer changes at midnight.** The reference price and the
  wait for later prices (what's needed after the known prices only below
  the estimate for the night after them) depended on whether tomorrow's
  prices were known, so at midnight - with exactly the same prices known -
  they switched on and a night plan made a minute earlier could shrink or
  disappear. They now depend on how many hours of known prices are left:
  they apply while more than 6 hours are left (with only today's prices
  that is before 18:00, as before), also in the evening once tomorrow's
  prices are in. In the evening the planner therefore no longer buys
  ahead for what's needed after tomorrow unless it is cheaper than the
  night after the known prices; the full charge plan waits the same way.
  A charge planned to fill the battery when it was about to run low is
  still finished as planned; new prices coming in no longer end that.
  The `price_reference` reason `tomorrow_known` and `after_18` are
  replaced by `prices_late` (6 hours of known prices left or fewer).

## [2026.12.8] - 2026-12-05

### Changed
- **A spike sale is one block of at least the minimum charge duration.**
  Its average sell price must be above the sale floor (the margin
  included) and every quarter in it must still earn something - it is the
  highest-earning such block, no longer only the unbroken run of quarters
  above the floor around the peak, so a dear quarter just past a slightly
  cheaper one is sold too. A sale too small to fill one block of the
  minimum duration isn't made.
- **The automatic safety buffer no longer raises the spike sale's floor.**
  With it on, it is a margin on the house's use until buying back pays
  (how far the usage forecast may be off) instead of a reserve kept on top
  of the floor; the manual buffer still counts as before.

### Fixed
- **The night before a balancing charge now goes from the grid.** With a
  shortfall, a quarter is only taken from the grid when the battery doesn't
  reach the top afterwards, or when a planned charge lies between - and a
  scheduled full charge didn't count as one. The house then ran on the
  battery through the cheap night, only for the full charge to put it back
  a few hours later, while a block of about 0 kWh before it did go from
  the grid. The full charge now counts like the plan's own charges (it
  simply needs less), and its own quarters are never planned as house from
  the grid on top of the charge.
- **A full charge's size fits its window.** It used to estimate where its
  window would land at the grid charge speed - far too short on a slow
  charger - and took what was missing from that point, then picked a
  different window: a full charge planned in the morning could buy for
  the low point of the evening. The window is now found with the real
  charge speeds and the deficit worked out again at its start.
- **A full charge fills to 100 %.** The max SOC above it is only the limit
  for selling off a solar surplus, no longer what a full charge buys to.
- **A full charge waits for tomorrow's prices** while they aren't known
  yet (before 18:00) unless all of its charge is cheaper than the estimate
  for the night after the known prices - like the low charge plan's part
  after the known prices. A full charge that's already charging carries on.
- **The usage forecast never goes below 75 W an hour** when the short-term
  correction lowers it (it used to stop at 0).
- **"Sun covers the house" only where the sun is forecast.** A house from
  the grid block of about 0 kWh at night (little use forecast) now says
  "little use expected" on the status card and in the planning panel; the
  grid windows say whether the sun is forecast in them (`sun`).

## [2026.12.7] - 2026-12-04

### Fixed
- **While a spike sale runs, the plans no longer see the battery far below
  its floor.** Since 2026.12.1 the forecast took the whole sale off again
  while it was already running, from a battery that had already sold most
  of it. For as long as the sale ran, the low charge plan saw a deep
  shortage right after it and planned the house from the grid at peak
  prices and a charge in the evening, and the battery card showed the
  battery running to its floor. Now only what the rest of the sale window
  still takes comes off. When and how much is sold doesn't change; after
  the sale everything was already planned right.

## [2026.12.6] - 2026-12-04

### Changed
- **A spike charge no longer starts in the evening peak or runs into the
  morning's rising prices.** With the night limit on, the night's slow
  quarters often don't fill the battery, so the spike charge window grew
  at both ends into quarters at full speed - the tail of the evening peak
  and the first expensive quarters of the morning. From both ends of the
  window, a quarter whose buy price is above what its energy is worth at
  the peak (the peak price after the charge and discharge losses) is now
  left out. The night in between stays as it was, so the battery still
  goes into an expensive day well charged, just not always full; the sale
  is sized on the level it really reaches.

### Fixed
- **The low charge plan no longer plans in the spike charge's quarters.**
  It now leaves the quarters the spike plan already charges in alone, for
  a charge and for the house from the grid - before, it could count the
  same quarter twice and expect more in the battery than really goes in.
  Their prices still count for its own limits.

## [2026.12.5] - 2026-12-03

### Fixed
- **A spike charge at night now fills the battery.** Since 2026.12.2 the
  spike plan fills the battery in the cheapest stretch of its window and
  takes the house from the grid in the rest. How long that stretch had to
  be came from the window's average charge speed - with the night limit
  on and a window starting before 22:00, the fast evening quarters made
  that average too high, so the night block was too short and the battery
  stopped short of full. The stretch, the level at the peak and the
  forecast now count what each quarter really adds.
- **Night limit on the battery: a night charge counts the charge
  efficiency.** With the battery's power measured the night charge speed
  is held on the battery itself, but its state of charge goes up less than
  that power (measured: about the charge efficiency). Every plan that
  charges at night - low charge, spike, full charge - counted the full
  speed and came out too short; they now take the night speed at the
  charge efficiency, so a night charge starts a little earlier. What a
  night charge costs from the grid is closer to what is really imported.

### Changed
- **No dear charge during the day for what's only needed after midnight.**
  While tomorrow's prices aren't known yet, a charge for what's needed
  after the known prices is only bought in quarters cheaper than the
  cheapest quarter of the last known hour - prices usually run on from
  there into the night, and a charge up to midnight simply carries on after
  it. On a dear day the plan used to buy in the afternoon (the cheapest
  quarters left today, still dear) to fill the battery by midnight; it now
  lets the battery use the band below the low threshold (never below the
  hard floor) and waits for tomorrow's prices. A cheaper midday is still
  used. From 18:00 without tomorrow's prices the battery is filled tonight
  as before.

## [2026.12.4] - 2026-12-02

### Changed
- **A spike plan without a sale is shown as what it is.** When the spike
  plan finds nothing worth selling at the peak, its charge is an ordinary
  charge: the price and battery cards label it "Buy" and the status card's
  block has no spike chip. The spike tile reads "Charge only" with the price
  spread, dimmed with an outline, plus why there's no sale - below the floor
  (in kWh), less than 1 kWh, or buying back would cost more. The plan has a
  new `sale_reason` (`planned`, `below_floor`, `too_small`,
  `bought_back_dear`), and the Spike status sensor reads
  "Charge only (€… → €…)" instead of "Active (…)" - an automation that
  matches on "Active" sees the difference.

## [2026.12.3] - 2026-12-02

### Fixed
- **Price card and battery forecast card show every planned block.** They
  drew only the next charge and the next sale, so a later block of another
  plan - for instance the low charge plan's evening charge behind a spike
  charge - was missing from the price card (the battery forecast's line did
  show it). Both now draw every block from the planning panel's list.

## [2026.12.2] - 2026-12-02

### Changed
- **Spike charge only for what fits, the rest of the window from the grid.**
  The spike plan's cheap window was one long charge, although the battery
  was full well before its end (after that the house simply ran on the
  grid). Now the battery is filled in the cheapest stretch of the window
  that gets it to full, and the rest of the window - where buying still
  pays, at most (peak price - Spike margin) x losses - is "House from grid":
  the battery stays as it is before the charge and full after it. The
  battery is filled at the window's cheapest prices, and the cards and the
  forecast show the house-from-grid block, the charge and a flat battery
  before it.

### Added
- **Balancing for free after a charge to full.** When a charge (low charge
  plan or spike plan) ends with the battery full and the plan goes straight
  on with "House from grid", that stretch holds the battery full with the
  charge setpoint on - like a full-charge cycle's hold - so the cells
  balance and the days-since-full clock resets the usual way, even when no
  cycle was due yet. Never longer than the house-from-grid stretch; a
  charge that doesn't end full, or without the house from the grid right
  after it, does nothing extra. Diagnostics: `balance_hold`.

## [2026.12.1] - 2026-12-02

### Added
- **Spike minimum SOC** (number, with the other spike settings): how far a
  spike sale may take the battery down, plus the Safety buffer and never
  below the low charge plan's own floor. It starts at the (solar deficit)
  minimum SOC, so nothing changes until it's set lower.

### Changed
- **Spike sale sized on what's really there.** The sale is worked out on the
  battery's level at the peak with the plan's charge - which stops at full,
  the house using the battery after it - down to the Spike minimum SOC. When
  buying back later pays, the house's use from the peak until the first
  paying stretch (as long as the shortest charge block) is kept back too.
  Less than 1 kWh to sell means no sale; up to now one quarter was always
  sold, even when the plan itself found nothing to spare.
- **A spike sale that would have to be bought back dearer is dropped.** If
  the low charge plan would buy - a charge or the house from the grid -
  before the sale ends at a price where selling doesn't pay, the sale is
  left out and the plans are worked out again without it. The charge stays.

### Fixed
- **Battery forecast with a spike plan.** The forecast kept the battery full
  from the end of the spike charge until the peak and, after the sale, put it
  at the charge target minus the sale - so the chart jumped up after the
  sale, the low charge plan didn't see the evening's real need until the
  sale had ended, and a long charge window showed a "solar surplus" in the
  night. Now the charge stops at the target (the grid feeds the house for the
  rest of the window), the battery runs down with the house's use until the
  peak, and the sale comes off what's really left.
- **Cards:** a spike charge shows what goes into the battery, not the whole
  window's energy (which includes what the house takes from the grid); a
  spike sale shows the level it really ends at; no sale = no sale block.

## [2026.12.0] - 2026-12-01

### Changed
- **Floor control's own target correction leaves out hot water.** The room's
  mean error over the day, which the next day's target is corrected by, no
  longer counts the minutes the heat pump makes hot water (also an
  anti-legionella run) nor the catching up after it - until the room is back
  within 0.2 °C of the wanted temperature, at most 4 hours. A long hot-water
  run lets the room cool through no fault of the model; counted, it raised
  the next day's target. The diagnostics show the hours left out
  (`day_skipped_h`).

## [2026.11.76] - 2026-11-30

### Changed
- **Heat pump forecast from floor control's plan.** With floor control in
  Full the heat pump runs by the floor-and-room model's plan, so the battery
  planning now takes the heat pump's electricity for the hours that plan
  covers (30) from it: the planned heat over the COP, plus the day model's
  base with one total meter. Past the plan, and in the other stages, the day
  model stays; the card's day totals follow. Played on three weeks of
  measured data: 0.9 instead of 1.1 kWh a day off on average (per 6 hours
  0.8 instead of 0.9).
- **Heat pump card, Floor tab:** a chart of the room under the heat chart -
  measured per hour, as the plan expects it, and the comfort band (wanted
  temperature ± 0.2 °C) - and tiles with the floor-and-room model's accuracy
  (6 hours ahead), its own correction of the target and today's starts (with
  how many the heat pump stopped by itself).
- **Heat pump card, Indoor tab:** with floor control in Full it shows the
  floor-and-room model (when learned, its check, its plan for the room and
  the heat pump's electricity, heat loss and floor-to-room figures) instead
  of the hourly model's self-check, which doesn't decide anything there. The
  notice "house warmer/colder than usual" isn't shown then either - the plan
  is the forecast. Without floor control in Full nothing changes.

### Fixed
- **Floor tab: no text for "room below the comfort band".** Since 2026.11.73
  a run started because the room was below the comfort band showed an empty
  reason on the card.

## [2026.11.75] - 2026-11-30

### Fixed
- **Floor control counted hot-water heat as heat for the floor.** In Full the
  heat delivered was the measured heat whenever the heat demand was on - also
  while the heat pump made hot water (a hot-water or anti-legionella run, the
  three-way valve on hot water), when none of it goes into the floor. A run
  then ended as "delivered" after its minimum time and, once the hot water
  was done, floor control waited for a new run's worth of heat owed while
  the room was already below the comfort band. With the heat pump's status or
  valve on hot water the heat now isn't counted: the heat owed runs on, the
  heat demand stays on and the floor is heated as soon as the heat pump is
  back on it. Without a heat pump status/valve nothing changes (hot water
  can't be told apart from the measured heat alone).

## [2026.11.74] - 2026-11-30

### Fixed
- **Floor control: the room stayed under the comfort band for hours without
  heating.** The model of the floor and the room nudged its floor estimate
  towards what the measured room showed only very slowly (about 0.02 °C an
  hour). When the model believed the floor warmer than it was, it kept
  expecting the room to warm up by itself, planned no heat and even ran
  ahead of the plan, so nothing was owed while the room sat 0.3 °C under the
  wanted temperature. The floor estimate now follows the difference five
  times faster and is right again within a few hours. Played on two weeks of
  measured data with a deliberately wrong model (sun and floor heat off), cold
  weeks: in-band hours 14.4 -> 15.3 a day, too-cold daytime hours 1.1 -> 0.5;
  with a right model: the same in-band hours, fewer too-cold hours. In mild
  weeks the wrong model gains nothing (0.1 h a day more too cold).
  Starting below the band whenever the plan asks heat (also tried) made no
  difference in the replay and is not included.

## [2026.11.73] - 2026-11-30

### Fixed
- **A run cut short by a restart or update.** Since 2026.11.72 a heat demand
  found on when floor control takes over ends at once when no heat is owed -
  but the heat owed from before the restart was dropped too, so a run that
  had just started for a cooling room was stopped and floor control had to
  gather a whole run's worth again. The heat owed is now kept over a break
  of up to 15 minutes: the run goes on; a demand with nothing owed still
  ends at once.

### Changed
- **The room below the comfort band: a run starts as soon as heat is owed**
  (more than 0.2 °C under the wanted temperature), instead of waiting until a
  whole minimum run's worth is owed. In the band it still gathers a run's
  worth (runs of about 45-60 minutes). Played on two weeks of measured data:
  a little less time too cold, hardly more starts.

## [2026.11.72] - 2026-11-29

### Fixed
- **A needless run of 45 minutes after each restart.** When floor control
  took over in Full with the heat demand already on (after a restart or an
  update, or when the thermostat had asked for heat), it counted that as a
  run it had just started and held it on for the minimum run time - also
  with nothing owed and the room warm enough. A heat demand found on is now
  ended at once when no heat is owed; the minimum run and pause hold only
  for runs ESS Manager starts itself.

## [2026.11.71] - 2026-11-29

### Changed
- **Floor control's runs about 45-60 minutes instead of 1-2 hours:** a run
  starts once the heat owed is worth one minimum run (2026.11.70: one and a
  half). The long runs put a lot of heat into the floor at once; the room
  went on warming afterwards and the floor cooled down far before the next
  run. Played on two weeks of measured data: the same or slightly better
  comfort and a floor that stays steadier, for about two more starts a day
  (none by the heat pump itself). The 45 minutes on stay a minimum: a run
  goes on as long as heat is owed.

## [2026.11.70] - 2026-11-29

### Changed
- **Floor control steers by its own model of the floor and the room.** Two
  temperatures - the floor with the water in it, and the room - learned once
  a day from the house's hours of the last 60 days (heat loss, the floor's
  heat into the room, the sun coming in a little late, the house's own heat)
  and checked on the last 7 days it doesn't learn from (the room 6 hours
  ahead within 0.15 °C). Every hour it plans the heat of the next 30 hours
  that keeps the room nearest its wanted temperature, within the heat pump's
  power: less heat before a sunny afternoon, warming up after a night
  setback spread out to the morning. Every minute it follows the house,
  nudged to the measured room. It needs a heat meter. Full is allowed once
  this model passes its check; the hour-by-hour house model's self-check no
  longer decides it. It's learned with the daily house fit, and on its own
  right after a restart or an update when it's missing or from another day
  (the day's house fit then comes from the store) - so not only after
  midnight. Played on two months of measured data of a floor-heated
  house: twice as many day hours within ±0.2 °C of the wanted temperature as
  with the thermostat, the same energy.
- **Its own correction:** the room's mean error over the day's hours while it
  steers - half of it is taken off the next day's plan (at most 0.3 °C); the
  wanted temperature stays what's set.
- **Safety net:** in Full, a room 0.7 °C too cold for 2 hours or 1.2 °C too
  warm for 3 hours hands the heat demand back to the thermostat until
  midnight (the card says why).
- **The return setpoint follows the return while the compressor runs**, in
  the Return setpoint and the Full stage: never below the return (rounded up
  to the setpoint's step, raised at once as it rises). Measured on a Qube it
  hardly modulates on its setpoint but switches off once the return is a
  little above it and starts again after a pause - with the return rising
  during a run, a setpoint for the floor at rest made it stop and start
  every 25 minutes, half of all starts. The run now ends when the heat demand
  does; a stop by itself all the same raises a margin above the return a
  step. Replaces lowering the setpoint step by step while running.
- **Fewer, longer runs:** a run starts once the heat owed is worth one and a
  half minimum runs (was half). The 45 minutes on / 20 off stay minimums.
- **The minimum floor temperature only with a floor sensor** - the measured
  screed. Without one (or while it has no value) it asks for nothing and
  floor control steers by the room; the card says the minimum needs a
  sensor. The planned minimum on the water temperature is gone: on mild or
  sunny days it made the house warmer than wanted.

## [2026.11.69] - 2026-11-29

### Added
- **The heat pump of floor control per 5 minutes in the diagnostics**
  (`heat_pump_5min`): for the last days the recorder keeps, the supply,
  return, floor and thermal power (mean, lowest and highest per 5 minutes)
  and the circulation pump from the short-term statistics, plus every
  change of the return setpoint, the heat demand switch, the thermostat's
  helper and the Qube's status and three-way valve. Shows when the
  compressor runs, pauses on the return setpoint and starts again. Read
  only when the diagnostics are downloaded; nothing changes in how the
  integration plans or controls. Details in docs/control.md#diagnostics.

## [2026.11.68] - 2026-11-29

### Fixed
- **The house's own data was missing from the diagnostics after a
  restart.** It came from the house model's daily fit, and after a restart
  that day's fit comes from the store - so `house_data` only appeared after
  the next midnight. When there's no fit since the start the series are now
  read for the diagnostics the same way the fit reads them (`source`
  `read_now`; `last_fit` otherwise), without learning anything. The reading
  of the series is now one part shared by the fit and the diagnostics.

## [2026.11.67] - 2026-11-29

### Added
- **The house's own data in the diagnostics** (`house_data`): per hour the
  series the heat pump's house model learns from - room and outdoor
  temperature, the heat pump's electricity and heat, solar, wind, COP, the
  household's own electricity, the thermostat's wanted temperature and
  heat demand, the hours floor control switched the heat demand and the
  minimum floor temperature's heat - over about 60 days; the room
  temperature's lowest and highest value per hour up to now, the room per
  5 minutes of the last days and every hour record of floor control. So
  the house can be studied, and other ways of heating it played, from a
  diagnostics download alone. Read only when the diagnostics are
  downloaded; nothing changes in how the integration plans or controls.
  Details in docs/control.md#diagnostics.

## [2026.11.66] - 2026-11-26

### Fixed
- **A night charge that should fill the battery stopped after its first
  block.** While tomorrow's prices aren't known the reference price of the
  last week holds back what is needed after the known prices - except when
  the battery would drop below the low threshold within 12 hours; then the
  plan fills the battery in the cheapest quarters left. But the first block
  lifted the forecast above the threshold, the reference came back, and a
  night price just above it dropped the rest of the fill: the battery
  stayed far from full before a dear day. A charge planned under that
  safety net is now finished as planned - the reference stays out until the
  end of the last block of that plan within those 12 hours (`price_reference`
  shows `reason: fill_plan` and `fill_until`). A charge planned after that
  (a dearer morning, say) is held back by the reference as before. No new
  setting.

## [2026.11.65] - 2026-11-24

### Added
- **A notice when planning stops on an unexpected error.** A cycle that
  keeps failing on an error none of the other notices covers (a bug, a
  recorder error, data it can't handle) used to show only in the log, with
  the battery idle under direct control. After 15 minutes there's now a
  notice in Settings > Repairs with the error; it goes away with the first
  cycle that works. A sensor without a value or the wait right after a
  start don't count - they have their own notice or need none. The notice
  says where in the code the error happened, and the diagnostics show the
  last steps (`coordinator.last_traceback`).

### Fixed
- **Planning stopped when the full charge's cheapest session ran up to the
  last known price.** The session is planned half an hour longer for the
  slower last part; when it charged up to the end of the known prices,
  those extra quarters lay past them and every cycle stopped on
  `IndexError: list index out of range` - with direct control the battery
  stayed idle until new prices made another session cheaper. The extra
  quarters now only count within the known prices.

### Changed
- **The solar forecast notice also covers a sensor that's unavailable or
  gone.** Planning went on as if there was no sun from it without a
  notice; now it shows after 15 minutes (not in the first 10 minutes after
  a start), just like a sensor with an unreadable forecast.
- The "learn more" link of the problem notices points to the problem
  notices section in `docs/control.md`.

## [2026.11.64] - 2026-11-24

### Added
- **Planning goes on when the price sensor drops out.** Day-ahead prices
  don't change once they're published, so the last complete lists of today
  and tomorrow are now stored (they survive a restart). When the price
  sensor is unavailable, unknown or gone, has no list for today, or shows
  another day's list (recognised from `raw_today` / `raw_tomorrow`), the
  plans use the stored prices; after midnight the stored tomorrow is today.
  Planning only stops when there's no list for the current day at all.
- **The price integration is reloaded when its sensor has no good
  prices.** The integration the price sensor belongs to is reloaded by
  itself (looked up from the sensor, no new setting): after 5 minutes (not
  within 10 minutes of the start), then after 15 and 30 minutes, then
  every hour, starting over once the prices are back. Not while that
  integration is loading or disabled, and never for a sensor without an
  integration (a YAML template, say). Each reload is logged.
- A notice *Planning on stored prices* and a label on the price card, only
  once two reloads didn't help. *Planning paused* only comes when there are
  no stored prices for now either. Diagnostics: `coordinator.price_reload`
  and `coordinator.price_cache`.

## [2026.11.63] - 2026-11-23

### Fixed
- **Floor control stays in Full with a minimum floor temperature.** The
  house model's nightly self-check played the hours floor control switched
  the heat demand itself without the minimum floor temperature: it heated
  nothing once the room was above the wanted temperature, while the real
  floor kept getting the minimum's heat. The first days with a minimum
  then failed the self-check and floor control fell back from Full to
  Return setpoint (the thermostat switching again). Now the heat the
  minimum asks is kept per hour while floor control switches, and those
  hours are played with it. For hours from before this version it is read
  back once from the history of the minimum floor temperature number (only
  on days below the heating limit).

### Changed
- **Self-check above the minimum floor temperature.** With a minimum giving
  most of the heat, the energy test now compares only the heat above it -
  measured, model and usual pattern alike. Otherwise the timing of the heat
  pump's runs decides the result and the usual pattern, flattened by the
  minimum, scores as well as any model, so the model failed after a few
  weeks however good it was. A day with less than 1 kWh above the minimum
  isn't a test day; the indoor temperature test is unchanged, and wrong
  models are still turned down. Without a minimum nothing changes.
  Diagnostics: `review.per_day[].min_kwh`. The house model is checked
  again right after the update.

## [2026.11.62] - 2026-11-20

### Changed
- **Minimum floor temperature only in the heating season.** It now only
  counts while today's mean outdoor temperature is below the heating limit
  the day model learned (its balance temperature). On warmer days - summer,
  and warm days in spring and autumn - it asks for no heat and the 2 °C
  comfort limit doesn't apply; the card says so under the setting, and the
  setting itself is kept. Before, a minimum above the wanted temperature
  kept the heat pump running every few hours on mild summer evenings. The
  house's normal heating is unchanged. Diagnostics: `min_floor.mode`
  `off_season` and `min_floor.season`.

## [2026.11.61] - 2026-11-20

### Changed
- **Floor sensor: two emissions, falling back to the room.** With a floor
  sensor in the screed the floor's emission is learned twice - against the
  room and, apart, against the screed on the running hours that have the
  sensor. The screed's is used once it fits (30 hours, error at most 25 %)
  and the sensor has a value; otherwise the room's. Before, the screed
  became the only reference once most hours had it, and if that didn't fit
  floor control dropped back to watching; a sensor without a value used the
  screed's emission against the room. Diagnostics: `model.ref`,
  `ref_reason`, `room_fit`, `slab_fit`; the Floor tab shows which reference
  is used.
- **Minimum floor temperature with a floor sensor: the measured floor.** The
  number is then the measured floor temperature, watched every minute from
  the moment the sensor is set up: below the minimum - 0.2 °C the floor is
  too cold until the minimum + 0.2 °C, and in the Full stage the heat demand
  goes on and stays on while it lasts, also when nothing else is planned.
  Planned as the heat a floor at the minimum gives the room. The card shows
  the measured floor under the setting. Without a floor sensor nothing
  changes in what the number means.
- **Comfort limit 2 °C while the minimum floor temperature asks for heat.**
  Floor control switches the heat demand off only at 2 °C too warm (2.5 °C
  straight away) instead of 1 °C (1.5 °C) - with a floor sensor while the
  floor is too cold, without one while the minimum is above the wanted
  temperature. On sunny days the room gets warmer; the too-cold side is
  unchanged.

## [2026.11.60] - 2026-11-20

### Documentation
- **README shortened** to a plain overview: what the integration does,
  screenshots, requirements, installation, getting started and a table of
  documentation pages. The detailed explanations moved unchanged to
  `docs/`, one page per topic: battery planning, prices, electric car,
  heat pump, setup, control and dashboard cards. Links between the pages
  point to the right page; the "learn more" link of the usage-source
  notice and the floor-control setup text now point to these pages.
- **Changelog made generic:** older entries no longer refer to specific
  installations or dates of measurements.
  No change in behaviour.

## [2026.11.59] - 2026-11-19

### Documentation
- **README rewritten.** A new introduction with everything the integration
  does (battery planning, control, prices, electric car, heat pump,
  insight, cards), a table of contents, and screenshots of all seven
  dashboard cards (rendered with the cards themselves on demo data, Home
  Assistant's default dark theme). The sections now describe how things
  work today - the per-version history notes ("as of ...", "up to then
  ...") are gone; that history stays here in the changelog. "What changed
  vs. the original hand-written version" is a short "Where it came from".
  No change in behaviour.

## [2026.11.58] - 2026-11-19

### Cards
- **Price card: the reference price as a line.** A dashed line across the
  whole chart, the part without prices yet included, at the reference
  price of the last week ("ref € 0.33"; a buy price, so not in the sell
  view). Bold while it's in use - the battery's plans while later prices
  aren't known, or a car's "full by" waiting for the next day's prices -
  faint otherwise. The scale takes it in, so it's always on the chart; a
  tooltip says what it is.

## [2026.11.57] - 2026-11-18

### Electric car
- **"Full by" after the known prices: the reference price decides.** When
  the car has to be done (an hour before the time given) later than the
  prices known so far, the known quarters are only used at or below the
  reference price of the last week (the one the battery planning uses
  since 2026.11.50). What they don't bring in waits for the next day's
  prices, as long as it fits at the maximum current between the end of the
  known prices and the time it has to be done - planned from the end of the
  known prices on, so it still charges in time when no new prices come in.
  Once they're in, the cheapest quarters as before. Doesn't the rest fit,
  or no reference price yet: as before. A planned "full by" (not plugged in
  yet) is forecast the same way instead of as a calm charge from its start.
  New in the plan and the session attributes: `price_ref`, `wait_kwh`,
  `wait_from`; the plan's answer says what waits.

### Cards
- **EV card: the waiting part.** In a "full by" charge plan the window
  after the known prices shows "price not known yet" (left out of the
  estimated cost), with a note on what waits, from when, and the reference
  price.

## [2026.11.56] - 2026-11-18

### Heat pump
- **The forecast's wind from the wind sensor.** A wind speed sensor with a
  forecast list of its own (datetime + wind_speed per hour) now also gives
  the forecast's wind speed - per hour, and per day where it has 12 of the
  day's hours - so the model learns and forecasts with the same source.
  The wind direction and the temperature stay the weather entity's.
  `heat_pump.wind.forecast` shows the source.

### Cards
- **Heat pump card: the wind's progress.** Until the model uses wind, the
  Signature tab shows a Wind tile with the cool days with wind against the
  days needed ("learning"); once it does, the wind term as before.
  `heat_pump.wind.cool_days` counts the days the day model counts (cool days
  with a measured wind).

## [2026.11.55] - 2026-11-17

### Heat pump
- **Wind history from the wind sensor itself.** The start of the hourly wind
  series is now read per part: the speed from the wind speed sensor's own
  recorded states when one is set (useful when it has no statistics yet),
  else from the weather entity; the direction from the direction sensor,
  else from the weather entity. Before, only the weather entity was read.
- **Tried again a day later** when nothing could be read (for example a
  weather entity left out of the recorder) - before, it was tried once.
- With a wind sensor, the house model and the cooling fit fill the hours its
  statistics lack from the series recorded by ESS Manager.
- `heat_pump.wind.read` in the Status sensor and diagnostics: when the
  recorder was read, the states per entity and the hours of speed and
  direction it gave.
- **A day's wind needs 12 hours.** The live wind and direction only go into
  a day's journal row when at least 12 of its hours have them - a few
  evening hours after a start or an update aren't the day's wind (they
  counted towards the 21 days). Right after the recorder is read, a day the
  series has (12 hours or more) gets the whole day's wind instead of an
  earlier value from a few live hours; a direction from a few hours only is
  dropped.

## [2026.11.54] - 2026-11-17

### Heat pump
- **Wind from the weather entity.** Without a wind speed or wind direction
  sensor of its own, the heat pump model now takes them from the weather
  entity's current state (wind speed converted to m/s, wind bearing) -
  nothing to set up. Since a weather entity has no statistics, ESS Manager
  keeps its own hourly wind series (about two months) and, once, reads the
  recorder's ~10 days of the weather entity's states to start with. Journal
  days without wind are filled from it. Learning and forecasting then use
  the same source. A wind sensor that is set still wins.
- **The day model uses wind sooner.** Wind is used once it's known on 21
  cool days (or, as before, on 60 % of them): with a long journal from
  before a wind source that took most of a winter. Days without wind now
  count at the median wind of the days that have it instead of 0, which
  pulled the wind term. The wind direction keeps its own rule (30 cool days
  in 3 directions).
- New in the Status sensor and diagnostics: `heat_pump.wind` (hours
  recorded, source, journal days with wind, days needed).

## [2026.11.53] - 2026-11-17

### Cards
- **Status card: the grid setpoint by hand.** While Automatic control is
  off, an orange block under the header has a slider for the grid setpoint
  - only with a setpoint entity set up (with "Status sensor only" there's no
  switch and no slider). The slider runs over +/- 20 kW (the inverter's
  whole range, within the entity's own min/max) in the entity's own step,
  with - / +, and quick picks at +/- 20 kW, idle and 80 % of the configured
  max battery charge and discharge power. A value is sent once when you let
  go or press a button; a separate readback is shown next to it. The plan
  blocks are greyed and can't be used meanwhile.

### Control
- New service `ess_manager.manual_setpoint` (`power_kw`, + = charge, or
  `idle`): converts to the setpoint entity's unit, sign and step and sends
  it once - only while Automatic control is off. Logged in the diagnostics'
  `decisions_24h` as action `manual`. The Status sensor's `control`
  attribute has a `manual` part with the slider's range, step and quick
  picks.

## [2026.11.52] - 2026-11-17

### Electric car
- **EV charger control switch and manual charging.** With a charger of its
  own (Victron EV charger or zappi) there's a new switch **EV charger
  control**, also on top of the EV card ("Automatic charging"). On (default):
  the charger follows the plan, as before. Off: the plan is still shown but
  greyed, marked "not active" and not usable; nothing of it is sent to the
  charger and no EV notifications go out. Instead an orange block on top of
  the card has three buttons - **Slow** (zappi Eco, Victron minimum
  current), **Fast** (zappi Fast, Victron maximum current) and **Off** - that
  send one command each; the button matching the charger's own state is
  highlighted, and the buttons are greyed out while no car is plugged in.
- **From grid / From battery** at the top of that block: from the grid the
  grid setpoint goes up by what the car takes, so the house battery stays
  out of it; from the battery the car counts as house usage. Kept across
  restarts.
- With direct control, switching **Automatic control** off switches EV
  charger control off too, and it can't be switched on again until
  Automatic control is on. Before, Automatic control alone paused the
  charger. Switching EV charger control on again sends the plan's values
  afresh.
- New service `ess_manager.ev_manual` (used by the card); diagnostics show
  the switch, the source and `ev.manual`.

## [2026.11.51] - 2026-11-16

### Cards
- **Status card: a running block is outlined.** A charge, sale or
  house-from-the-grid block now gets an outline in its own colour (blue,
  red, purple) while it runs - until its stop time, also once the target is
  reached. A block driven by the spike, negative price or full-charge plan
  is outlined in that plan's colour, but now also only while it runs: before,
  that outline showed as soon as the plan existed, so it didn't tell whether
  the block was running. The chip naming the plan stays as before.
- **Status card: the plan chip fits in a narrow block.** With three blocks
  side by side (and on a phone) the chip ("Negative price", "Spike",
  "Balancing") ran into the next block. In a narrow block it now shows only
  the plan's icon (the name as a tooltip), and on a phone the block names
  are set a little tighter so name and chip fit.

## [2026.11.50] - 2026-11-16

### Planning
- **A reference price from the last week while tomorrow's prices aren't
  known.** Until tomorrow's prices are published, the planner only saw the
  rest of today: on a day that is dear as a whole, the house was taken from
  the grid and the battery was topped up at prices well above what a charge
  normally costs, just because they were the cheapest left today. Now a
  reference price is worked out - per day the average buy price of its 6
  cheapest hours, the median over the last 7 days (at least 3) - and while
  no prices after today are known, the house only comes from the grid below
  min(lowest known price, reference) after the charge and discharge losses,
  and what is needed after the known prices is only bought at or below the
  reference; the rest waits for tomorrow's prices. Safety net: from 18:00,
  or when the battery would drop below the low threshold within 12 hours,
  it plans as before. Needs before the end of the known prices are never
  held back. Once tomorrow's prices are in nothing changes. The day prices
  come from those the savings card keeps (days missing in it are now kept
  when read from the recorder). New attribute `price_reference` (price,
  whether it applies and why, value per day). No new setting.

## [2026.11.49] - 2026-11-15

### Cards
- **EV card: easier state-of-charge controls, also on a phone.** The
  controls for the state of charge now and the target (in the panel for the
  plugged-in car and when editing or adding a session) sit one under the
  other over the full width instead of side by side, which doubles the
  slider's precision on a narrow screen. The slider is bigger (thicker
  track, larger thumb) and a vertical swipe over it scrolls the page
  instead of moving it. Next to the value come **−** and **+** buttons
  (1% per tap, hold to keep going), and the value itself is a field: tap
  it and the number pad opens; the number is applied on Enter or when
  leaving the field, empty or nonsense puts the old value back, out of
  range is held to 0-100, and the state of charge still stops at the
  target and the target at the state of charge. Under the target come
  quick picks 60 / 70 / 80 / 90 / 100%. The card doesn't redraw while a
  value is being typed. The charging current and kWh sliders are
  unchanged.

## [2026.11.48] - 2026-11-14

### Electric car
- **Predictions from the plug-in log per block the car is plugged in.**
  With a charger of its own (Victron or zappi), once the plug-in log covers
  the usage lookback, a predicted session is now a block in which the car
  is plugged in in more than half the weeks (same weekday, followed up to
  36 hours past midnight, at least an hour), instead of a group of plug-in
  times within two hours of each other. A car plugged in on the same
  evening every week at times further apart than that now gets a session:
  from when it's there in most weeks to when it's still there in most
  weeks, "full by" the usual chosen time (at most the block's end) or the
  block's end. The average energy, car and way of charging come from the
  connections touching the block.
- **Taken over from the earliest plug-in.** Such a session carries
  `plug_from` (the earliest plug-in of its block, also in the attribute):
  plugging in from then on takes it over, so an early plug-in still charges
  "full by" in the cheapest quarters from that moment.
- **No predictions from the charging energy with a charger of its own.**
  Its charging hours follow what the planning chose for "full by", not when
  the car was there, so until the plug-in log covers the lookback there are
  no predictions. Without a charger of its own nothing changes.

## [2026.11.47] - 2026-11-14

### Low charge plan
- **Room for a sunnier afternoon than forecast.** When a charge block
  stops lower because the sun after it would fill the battery (2026.11.46),
  that check now counts the high side of the solar forecast - Helios
  Forecast's p90 or Solcast's pv_estimate90 - instead of the forecast
  itself. A block before the sun then leaves room for an afternoon as
  sunny as the forecast's upper band, instead of exporting what didn't fit.
  The check that no hour before the sun drops under min SOC plus the
  Safety buffer stays on the forecast itself. Hours without a band (and the
  current hour, whose band only covers its later quarters) count the
  forecast. On an ordinary day the battery can end a little under 100%
  after such a block.
- **A later block at the top no longer hides the sun after it.** The hours
  a block looks at for that check used to end at the next block. A next
  block starting while the battery would already be full can't make room,
  so the hours now go on past it; only a later block that still has room to
  fill ends them.

### Diagnostics
- **The high side of the solar forecast with Solcast's day sensors**: each
  day sensor covers only its own day, so an hour now takes the p90 of the
  sensor that covers it. Before, every hour of such a setup came out empty
  (the other day sensors had no p90 for it). The normal Solcast forecast is
  read as before.

## [2026.11.46] - 2026-11-14

### Low charge plan
- **A charge block no longer buys what the sun after it sends to the
  grid.** When the solar forecast after a block - up to the start of the
  next block - would take the battery over 100%, the block now stops that
  much lower. It keeps its quarters (so its minimum duration) but stops
  earlier on its level, and the sun fills the battery to the top. It never
  stops so low that an hour in between drops under min SOC plus the Safety
  buffer. What's then not bought before the sun can go to a block after it.
  Before, a block lengthened to the Minimum charge duration, or one in the
  sunny hours, could fill the battery so far that the afternoon sun went to
  the grid while that energy had just been bought.

### Diagnostics
- **The high side of the solar forecast per hour** (`solar_120h_p90`): the
  p90 of Helios Forecast (summed over its sensors, None for an hour without
  a band yet) or Solcast's pv_estimate90. Only in the diagnostics for now,
  not used in the planning.

## [2026.11.45] - 2026-11-13

### Floor control
- **Minimum floor temperature** (new number **Floor control minimum floor
  temperature**, on the Indoor tab of the heat pump card under the buffer
  range; 0 = off, the default). The floor is kept at least at this mean
  water temperature for comfort. Because the water can't be measured while
  the circulation pump stands still, it is planned: the heat the floor
  gives off at that temperature (U × (minimum - wanted room)) is the least
  floor control's heat plan asks per hour. In the Full stage ESS Manager
  switches the heat demand for it and the house forecast includes it (the
  comfort limits still win); in the Return setpoint stage only the return
  setpoint is held up (never below minimum - half the supply-return
  difference, rounded up to the step).
- **Warning when the minimum makes the house too warm**: from the house
  model ESS Manager works out the temperature above which the floor gives
  off more heat than the house loses over the next 24 hours (mean wanted
  room + mean heat needed ÷ U, at the forecast weather, sun and the house's
  own electricity included). A minimum above it shows a warning bar under
  the setting; the limit follows the weather. Diagnostics: `min_floor` in
  the floor attribute.

## [2026.11.44] - 2026-11-13

### Floor control
- **The response check needs as many running hours as the heat pump's
  steadiness asks** (24 fixed before). Before ESS Manager may also switch
  the heat demand (stage Full), the heat pump has to show in the Return
  setpoint stage that it delivers the target power. Each settled running
  hour's error (|delivered - target| / target) must now on average be at
  least 2 standard errors below the 30 % limit: needed = (2 × spread ÷
  (0.30 - average error))², at least 8 and at most 24 hours. The hours also
  have to come from at least 3 separate heating periods (runs more than 6
  hours apart, such as different nights), so a single long night isn't
  enough. A heat pump that follows closely reaches Full after 8 hours over 3
  nights instead of 24; one that wavers still needs up to 24. The check keeps
  running in Full, as before. Diagnostics: `response.needed`,
  `response.periods`, `response.sd`; the Floor tab of the heat pump card
  shows the hours and periods still to go.

## [2026.11.43] - 2026-11-13

### Heat pump - house model
- **Yesterday no longer drops out of the self-check.** The house model is
  fitted once a day in the first cycle after midnight. Home Assistant
  writes an hour's statistics a few seconds after the hour, so that cycle
  could come before the last hour of yesterday was there - and a test day
  only counts when it's complete, so all of yesterday was left out until
  the next night (the self-check was always a day behind). The fit now
  waits until yesterday's last hour is in the statistics, trying again
  every 5 minutes; after two hours (a sensor that stopped) it fits without
  it, as before.
- **The number of test days needed follows how much the days differ**
  (10 fixed before), like the learned thermostat's switches. Each test
  day's margin is 0.9 × the usual pattern's error minus the model's error
  (per 6-hour block); the average margin must be at least 2 standard
  errors above zero. Needed = (2 × spread ÷ average margin)², at least 6
  and at most 14 (the test window): steady good days pass after 6, days
  that differ a lot need more, and with more than 14 needed the model
  isn't used until steadier days come in. The temperature test and the
  drift guard are unchanged. Diagnostics: `review.needed_days`,
  `review.needed_raw`, `review.margin_kwh`, `review.margin_sd_kwh`; the
  Indoor tab of the heat pump card shows how many days are needed. The
  house model is checked again right after the update.

## [2026.11.42] - 2026-11-13

### Settings
- **The grid/inverter setpoint moved to the Battery control pages.** It
  belongs to the choice made there, so it's no longer on the Sensors page.
  With "Status sensor only" the Battery control page itself asks for the
  setpoint your own automation writes (and its polarity). With direct
  control the next page (Battery control - target) has an optional
  separate readback - what the inverter actually took over - for when the
  entity ESS Manager sets is only an in-between; left empty, that entity
  itself is the readback, as before. A readback equal to the controlled
  entity is cleared on saving, and switching between the two choices no
  longer leaves an older value stored unseen. Existing settings keep
  working unchanged; nothing to do after the update.

## [2026.11.41] - 2026-11-13

### Cards
- **Status card: with nothing planned the three blocks share the full
  width.** Sell, charge and house-from-the-grid without a plan used to
  shrink to three narrow strips on the left of the row (the narrow strip is
  meant to give a planned block more room). When none of the three has a
  plan they now divide the row evenly; with a plan an empty block stays a
  narrow strip, and on a phone (blocks under each other) nothing changes.

## [2026.11.40] - 2026-11-13

### House from the grid
- **Cheap quarters from the grid also when a charge fills the battery
  first (solar deficit).** With a shortfall every quarter at or below the
  price limit is taken from the grid - so an unplanned load comes from the
  grid at that low price - but only while the battery stays under 100% in
  every later hour. That check counted a planned charge's overshoot above
  100% in every later hour, although the battery stops at the top: cheap
  sunny quarters after a night charge were left out while the battery would
  in fact never reach 100% again. In a solar deficit the levels are now
  followed with the battery stopping at 100%, and a quarter after which the
  battery does reach the top still goes from the grid when a planned charge
  lies between it and that moment (that charge then needs less). Without a
  charge in between it stays out, as before: what's kept would go to the
  grid later. In a solar surplus nothing changes.

## [2026.11.39] - 2026-11-12

### Status
- **"Actief" also for a charge below the charge speed.** The Status went
  from "Start charge" to "Actief" only when the setpoint readback reached
  half of the charge speed. A charge that is deliberately slower - with the
  night limit, or with a car charging on the same grid - never got there and
  read "Start charge" for the whole charge, although the inverter had taken
  the setpoint. With direct control the Status now also compares the
  readback with the setpoint ESS Manager itself sent last: half of that is
  enough (from 100 W). The same for "Start discharge". Never stricter than
  before: what read "Actief" still does. The control itself doesn't change.

## [2026.11.38] - 2026-11-12

### Heat pump
- **The self-check plays the thermostat only on days with a known wanted
  temperature.** Test days from before the thermostat's history was kept
  have no wanted temperature per hour; with the learned thermostat they
  were played around a guessed one (the usual indoor profile), so the
  thermostat switched at the wrong moments and those days scored badly -
  a fault of the test, not of the house model. While the thermostat is used
  those days are now left out (`review.skipped_days`), the thermostat is
  compared with the smooth controller on the same days and the drift guard
  takes the newest known days. At least 10 test days are still needed. The
  house model is checked again right after the update.

## [2026.11.37] - 2026-11-12

### Heat pump
- **The house model's self-check per day in the diagnostics.** Only the
  total over the 14 test days was shown, so a model that just missed the
  limit gave no clue which days scored badly. `review.per_day` now lists
  each test day, newest first: its error and the usual pattern's per block,
  their ratio, the indoor error, the wanted temperature's range and how
  often it changed that day (a night setback or a change by hand), and the
  hours floor control switched the heat demand. Diagnostics only - the
  verdict is unchanged. The house model is checked again right after the
  update so the list is there at once.

## [2026.11.36] - 2026-11-12

### Heat pump
- **The thermostat is learned on fewer switches when they agree.** It
  always waited for 10 clean switches each way. Now the number depends on
  their spread: learned once the switch threshold is known to 0.1 °C (the
  room sensor's step) with about 95 % certainty - 5 each way when they are
  the same, more when they scatter (about 16 at a spread of 0.2 °C, at most
  30). The spread is the median absolute deviation, so one stray switch
  doesn't hold the learning up; a thermostat whose switches scatter widely
  is still recognised as modulating. The self-check still only uses the
  learned thermostat when it places the hours better. The house model is
  checked again right after the update. The Indoor tab shows the progress
  per direction, and the thresholds once learned.

## [2026.11.35] - 2026-11-12

### Heat pump
- **The house model's self-check in blocks of 6 hours.** Each test day was
  played blind from midnight and the energy compared per hour. With a
  heat pump that switches on and off, a run landing an hour off counted as
  two hours wrong, while that timing is the live control's job - it starts
  from the measured room every minute. The energy is now checked in blocks
  of 6 hours, each started again from the measured room and the heat
  measured before it, and compared per block with the usual pattern (same
  limit: at most 90 % of its error); the drift guard does the same. A model
  with a wrong heat loss, which the hourly check could let through, is now
  turned down; the indoor temperature check stays. The house model is
  checked again right after the update. `review.block_hours` in the
  diagnostics; the card says "per 6 hours".
- **Floor control Full no longer falls back on its own days.** The
  self-check played the days ESS Manager switched the heat demand itself
  with the learned thermostat, which didn't switch the heat pump then; after
  a few days in Full the model failed and floor control went back to Return
  setpoint, and to Full again once the days had aged out. The seconds per
  hour ESS Manager switches are now kept (stored with the heat pump's data),
  those hours are played as it plans them (smooth controller) and their
  thermostat demand time no longer counts for the heat pump's learned
  power. `review.ess_hours` in the diagnostics.
- **The floor is planned with the smooth controller.** Once the thermostat
  was learned, the floor's heat plan (and in Full the forecast) followed the
  thermostat's on/off blocks instead of easing off before the room is there.
  What ESS Manager plans itself now always uses the smooth controller; the
  thermostat still places the hours it switches in the forecast.

## [2026.11.34] - 2026-11-12

### Planning
- **A charge quarter is costed on what the grid really delivers.** With a
  Charge speed (the grid setpoint) above the battery's max charge speed -
  on purpose, so the inverter charges at its max without sun and the house
  is covered on top - every charge quarter counted the full setpoint as
  bought and the part the battery couldn't take as sold back at the bare
  price. That doesn't happen: the grid can't deliver more than the house
  and the battery take. It made every charge quarter look dearer, the sunny
  ones most (the sun already fills part of the battery), so a cheap midday
  price dip could rank behind dearer quarters around it and the charge went
  in just before the dip. What's bought per quarter is now the house's
  shortfall plus what the battery still takes up to its max after the sun,
  at most the Charge speed; nothing is counted as sold back.

### Other
- Update notes and code comments of 2026.11.33 reworded as general
  descriptions.

## [2026.11.33] - 2026-11-12

### Heat pump - floor control
- **The response check no longer starts over after a short hand-back.** A
  cycle with an input briefly missing (e.g. right after a restart), a
  restart or update, the thermostat switched off or cooling handed the heat
  pump back and also reset the start of the response check, so the running
  hours gathered so far were lost. The start is now kept; only setting floor
  control to *watch* starts the check over.
- **The return setpoint goes down in steps while the compressor runs.** A
  big drop below the current return made the heat pump switch off and
  start again instead of modulating down. While the compressor runs (Qube
  status *heating* / *compressor_startup* with the valve on CH; without a
  Qube device: thermal power above 0) the setpoint now goes down one step
  of the entity at a time, the next only once the return is within 0.1 °C
  of the current setpoint, never below the target. Up, compressor off, hot
  water, or the return already at the target: straight there. New in the
  diagnostics: `sp_goal` and `compressor_running`.

### Planning
- **The house from the grid instead of a charge in a price peak when the
  battery is about to reach its floor.** When the floor would be crossed
  before the cheap hours, the only way left was a charge in the quarters
  just before it - often the dearest of the day - because taking the house
  from the grid was only allowed below the lowest known price after the
  losses. A part that has to be met by a certain hour (the floor) may now
  take the house from the grid in any quarter before that hour: in the same
  quarter that always beats a charge. The battery then stays at the floor
  until the cheaper hours. Other (soft) parts keep the price limit.
- **Short-term correction of the usage forecast.** The usage forecast is a
  weekly pattern, so a load that started recently (or a house left empty)
  only shows in it after weeks. Every hour the last 3 complete hours are
  now measured against their forecast (car and separately metered heat pump
  left out, like the forecast); the difference per hour is added to the
  coming hours, fading out over 6 hours. Only from 0.3 kWh off over the 3
  hours together, both ways, never below 0. A difference rather than a
  factor, so an extra load adds the same to a peak as to a quiet hour. New
  attribute `usage_correction`; the forecast check keeps judging the
  pattern without it. After a restart it waits for 3 hours.

## [2026.11.32] - 2026-11-11

### Planning
- **A spike plan could buy at a price above the peak**: whether a day has a
  spike was worked out from the day's cheapest buy price, also when that
  quarter was already past. The charge then went in the cheapest window
  still ahead, without checking it still paid for itself - with a slightly
  lower margin it could charge right away at a price above the peak it was
  going to sell at. The cheapest buy price now only counts from the
  current quarter on. Once the spike's charge has run (its sale still ahead
  or running) the past low still counts, so a night charge for an evening
  peak keeps its sale.

## [2026.11.31] - 2026-11-11

### EV
- **A zappi charged before its planned block, out of the house battery**:
  between the windows of a "full by" ESS Manager put the zappi on Eco+, on
  the idea that its Grid CT clamp sat between the house and the Victron
  and Eco+ would only take solar. The clamp sits between the Victron and
  the grid - the point the Victron keeps at its grid setpoint - so Eco and
  Eco+ never see consumption: once started they keep taking more, the
  house battery covering it, up to the max current - also in the dark,
  draining the house battery. The zappi is now only on Eco or
  Fast in a planned or chosen charge (a grid or battery window, "now",
  "now, slowly") and on **Stopped** otherwise - also "on the sun"; a "full
  by" plan for a zappi no longer counts on the sun between its windows.
  With the min current equal to the max (both 13 A), "now, slowly" and a
  window run at Fast instead of Eco (which starts at 6 A and creeps up).
- The EV card's plan preview for a zappi likewise leaves out the sun.

## [2026.11.30] - 2026-11-10

### Planning
- **The house from the grid flipped on and off every minute**: with the
  battery nearly full after a night charge and the sun forecast to fill it
  right up to the top later on, whether the house may come from the grid
  ("the battery stays under the top in every later hour") changed with
  every small step of the battery level: House from grid / Standby every
  minute or two, visible on the grid meter as a wobble. A quarter that started from the grid is now finished
  that way, like a running charge window; a charge in that quarter still
  wins, and the next quarter is decided afresh.

### EV
- **A zappi mode command that never arrived wasn't sent again**: ESS
  Manager counted a mode as applied the moment it sent it, and a zappi
  showing something else afterwards as a change in the myenergi app (left
  alone). A command that got lost in the cloud left the car on Stopped with
  an active plan. A mode now counts as
  applied only once the zappi shows it; until then it's sent again every 3
  minutes (the cloud takes up to a minute, and the integration shows the old
  mode for a moment after a command), at most 4 times, then a warning in
  the log and the diagnostics. Retries show in `ev_charger_commands` as
  "(try 2)" etc. Once the zappi has shown the mode, a change in the app is
  still left alone.

## [2026.11.29] - 2026-11-09

### Heat pump
- **The thermostat's history read failed as a whole**: with every recorded
  update (2026.11.27) several come in the same second, now and then one with
  an unknown value; sorting those (time, value) pairs compared "nothing" with
  a number ("'<' not supported between instances of 'float' and
  'NoneType'"). They're sorted by time only now.

## [2026.11.28] - 2026-11-09

### Heat pump
- **The thermostat's history read can be checked**: after 2026.11.27 a
  thermostat could still show no switches, and a failed read only went to the debug log.
  Now the diagnostics show what the last read found (`thermostat_read`:
  rows, rows with a heat demand, switches, clean ones, or the error), a
  failure is logged as a warning and the read is tried again 30 minutes
  later instead of the next day. The history call passes its options by
  name, and falls back to the state changes alone on a Home Assistant whose
  call takes other arguments.

## [2026.11.27] - 2026-11-09

### Heat pump
- **The thermostat's history only held changes of its state**: a climate
  entity stays "heat" while its heat demand (`hvac_action`), wanted and
  current temperature change - those are attributes, and the history was
  read with only real state changes. So the learned thermostat (2026.11.20)
  never saw a switch, even after more than ten days,
  the house model's wanted temperature per hour stayed at the value of the
  start of the read, and a thermostat as the heat demand source gave no
  demand hours. Now every recorded update is read; the next read (at the
  start and once a day) takes in the last ten days at once.
- Home Assistant tests: one with the real recorder for this.

## [2026.11.26] - 2026-11-09

### EV
- **A running charge window kept growing**: a "full by" plan gives a quarter
  on its own a neighbour (no lone quarters). The rest of a window that's
  running counted as such a lone quarter too - with one quarter left it
  took the next one, every quarter again, so a running window could run on
  for hours and push out cheaper quarters later on. The rest of a running window
  (grid or battery, Victron and zappi) is no longer a lone quarter.

## [2026.11.25] - 2026-11-09

### Planning
- **A charge at full speed in the evening instead of slowly in the cheaper
  night** (night limit on the battery, prices incl. tax): every charge
  quarter counted as buying the full charge speed, the part the battery
  couldn't take as sold straight back. At night the battery only takes the
  night speed, so most of it looked "sent back" - bought incl. tax, sold at
  the bare price: a night quarter at 0.40 €/kWh came out at about 0.83 per
  kWh in the battery, dearer than 21:15-22:00 at full speed (0.54). What a
  charge quarter buys is now worked out per quarter: by day the charge
  speed, at night with the limit on the battery what the battery and the
  house take (nothing goes back; about 0.45 there), with the limit on the
  grid setpoint the night speed. For the low-charge and spike plans.
- Private regression fixtures (`make_fixture.py`) keep a supplier sensor's
  learned incl. line, as the same line entered by hand.

## [2026.11.24] - 2026-11-09

### EV
- **A switched-off "full by" session took its grid windows off the house's
  usage**: its energy no longer counted, but its grid part (the car's energy
  the house battery stays out of) still did - so in those hours the house's
  usage dropped to 0 or below on the battery chart, and the battery forecast
  and the plans counted on less usage than there was. Now a switched-off
  session counts for nothing at all (Victron and zappi; since 2026.10.29).

## [2026.11.23] - 2026-11-09

### Configure
- The night limit page's text describes the limit on the battery itself
  (2026.11.22): it still said the speeds limit the setpoint sent.

## [2026.11.22] - 2026-11-09

### Night limit on the battery
- With the battery's power measured (the battery power sensor), the night
  charge and discharge speeds are now limits on the **battery itself**, as
  if they were the inverter's own - they're there for a cool, quiet
  inverter at night. ESS Manager holds them with the house-from-the-grid
  loop (each cycle and in the fast loop): a night charge puts exactly the
  night speed into the battery with the house from the grid on top; a sale
  gives at most the night speed from the battery (house first, the rest to
  the grid); on standby a peak above the night discharge speed comes from
  the grid (`night_grid_kw` in the decisions). Before, they limited the
  grid setpoint: a night charge got less into the battery, and the oven at
  night came entirely out of the battery.
- The plans count the same way: a night charge adds the night speed plus
  the house it no longer feeds, a night sale exports the night speed minus
  the usual night usage, the battery forecast gives the house at most the
  night speed at night.
- The car's "full by" counts with it too: at night a battery quarter has
  only the night limit minus the house as room, so a car above that gets
  grid quarters at their real price instead of a battery quarter priced as
  if the battery gave it all.
- Configure: turning the night limit on now needs the battery power sensor
  on the battery page ("The night limit works on the battery itself").
  An existing setup with the night limit on but no sensor keeps the old
  grid-setpoint limit until it's configured again.

### Tests
- `tests/ha` rebuilt to 29 Home Assistant tests (also the night limit on the battery; no change to the
  integration itself): start-up (also waiting for the solar forecast), the
  Victron charging station (also a grid window keeping the house battery
  out), the zappi, a sensors-only charger on top of a grid charge, the
  charger settings page, the diagnostics download, a restart keeping
  sessions and the thermostat history, a cheap moment charging (also under
  the night limit), an unreadable SOC as a fail-safe idle, a frozen SOC
  noticed, a problem notice coming and going, the Helios solar forecast,
  prices incl taxes (manual), the dashboard cards, a DST day, the
  thermostat learned from the climate history, floor control with the
  Qube's status, heat pump steering (day/night, a change by hand, off),
  number settings restored before the first plan, the savings of today,
  the 09:00 question about the car with a tap on "No", the forecast check,
  the house from the grid following the battery - in the Europe/Amsterdam
  time zone.

## [2026.11.21] - 2026-11-08

### EV - myenergi zappi
- **A zappi as the charger** (myenergi integration): pick "myenergi zappi"
  and its device in Configure > Electric car. The same sessions as with the
  Victron charging station - plugging in, the questions, taking over a
  planned session, "full by", stopped early - with the charge mode instead
  of a current: now -> Fast, slowly -> Eco, the sun -> Eco+, a "full by"
  Fast in its windows and Eco+ between them, Stopped without a choice and
  once after unplugging. Assumes its Grid CT clamp between the house and
  the Victron. The energy and power from the charger's own meter.
- Each mode command and how long the meter took to follow (the myenergi
  cloud polls) in the diagnostics: `ev_charger_commands`.
- Locked without "charge when locked": `charger.blocked`, and the EV card
  says so.
- `ev.charger.type` (victron / zappi) and `zappi_mode` on the Status sensor.
- A zappi's "full by" counts the sun from its Eco+ threshold (the min
  current, about 1.4 kW on a phase) while its windows run at Fast - before
  it only counted sun from Fast's power, so it bought a bit more than needed.

### Tests
- Home Assistant tests in the repo, `tests/ha` (pytest-homeassistant-custom-component):
  start-up, the Victron charging station, the zappi, the charger settings
  page, the diagnostics download, a restart keeping sessions and the
  thermostat history, a cheap moment charging and an unreadable SOC as a
  fail-safe idle. Before, they lived outside the repo and were lost once.

### EV - plugged in during a planned session
- With a car whose battery size is known, the notification that the
  planned session is taken over talks in the **state of charge** the car
  shows instead of kWh: "from 60 % to 80 %. Is it at 60 %? Tap Yes, or
  fill in its state of charge" (a reply field "State of charge" next to
  Yes / Something else; without a planned state of charge it just asks).
  The answer sets what's needed to the plan's target and the plan stays.

### Status card
- The **planning panel** also lists the expected **solar surplus**, as on
  the price chart: its time, why (battery full / more than it can take)
  and the kWh to the grid, in yellow on the timeline. It's not a plan, so
  "next" stays on the next plan.

### Battery forecast card
- The **price in the tooltip** follows the price card's choice: buy
  (incl taxes) or sell (excl), labelled "Price · incl" / "Price · excl" -
  tapping the price card's header switches both. Without a choice both
  follow the sun as before (surplus: sell). Without prices incl taxes the
  bare price as before.

### EV card
- **A planned "full by" session's line shows its planned start** again
  (18:00 → 06:25), as set; when the charging starts later, its start goes
  with the blocks ("1 block from 20:45"). From 2026.11.5 the line showed
  the first charge window's start.
- **The car stopped short of the goal**: when the car stops charging itself
  while the sums still have a good part to go (at least 1 kWh and 10 % of
  what was needed), the Now block says so instead of "full by the sums":
  "The car stopped at about 80 % instead of 90 % - is its own charge limit
  set lower?" (or the kWh still to go, without a state of charge). New on
  the charger session: `stopped_early` {left_kwh, soc, target}.

## [2026.11.20] - 2026-11-07

### Heat pump - house model
- **The thermostat learned from the house**: the climate entity's history
  is read daily and every switch of its heat demand kept (room and wanted
  temperature at that moment, how long the run or pause before lasted).
  From those the switch-on and switch-off thresholds relative to the
  wanted temperature are learned (a generic thermostat's cold and hot
  tolerance), plus a minimum run or pause when the thermostat keeps one -
  no settings, any make (new `thermostat.py`). Switches within 15 minutes
  of a setpoint or mode change are left out; 10 each way needed. A
  modulating thermostat (scattered switches) is recognised and left alone.
- The heat pump's heat per hour of demand is learned (per outdoor
  temperature when there are enough mostly-on hours).
- The house model plays the hours **quarter by quarter** with that on/off
  thermostat (and the real wanted temperatures in the self-check), so the
  heat lands in the hours it really does. The self-check plays both ways
  and keeps the thermostat only when it places the hours better
  (`review.thermostat`). `MODEL_VERSION` 2026.11.20: relearned right after
  the update.
- Diagnostics: `thermostat_events` (the last 200 switches);
  `house_model.thermostat` shows what was learned.

### Status card
- **Planning panel readable on glass themes** (liquid glass and the like,
  whose card colour is see-through): the panel now has its own blur and a
  solid underlay (the theme's background colour) beneath the card colour,
  and the dimmed backdrop around it is a little darker and blurred - the
  cards underneath no longer show through the text.

## [2026.11.19] - 2026-11-07

### Status card
- **Planning panel**: tap a planned block (or its "+n") and a panel slides
  up with every plan from now on in time order - charges, sales, the house
  from the grid, full charge (with its balancing time) and the balancing
  wait, spike and negative price plans, solar export - each with its time,
  kWh, average price and the battery level after it, grouped by day, "now"
  / "next" marked, and a 24-hour timeline on top. New: `card_plans.all`
  (display.plan_overview).

## [2026.11.18] - 2026-11-07

### Status card
- **Sliding widths**: Sell, Buy and From the grid stay in one row; a block
  without a plan shrinks to a narrow strip (icon, name, "none") and the
  planned ones share the rest. A block narrower than about 200 px gets
  compact lines (no "kWh" and arrow: "5,1 🔋 67 %"; "0,2 kWh kept"). On a
  phone (up to 380 px) under each other, an empty block a low bar. Up to
  2026.11.17 the grid block went under the other two below 620 px.

## [2026.11.17] - 2026-11-07

### Status card
- **A "From the grid" block** next to Sell and Buy (with the house from the
  grid at low prices switched on): the current or next window the house
  is taken from the grid, a bar that fills while it runs, "+2" for the
  later windows (their times as a tooltip), and what it keeps in the
  battery - or "sun covers the house" (a peak then comes from the grid).
  Three side by side on a wide card, the grid block under the other two
  when narrower, all under each other on a phone. `show_grid: false` hides
  it. New attribute `grid_use_enabled`.

## [2026.11.16] - 2026-11-07

### The house from the grid at low prices
- **Every cheap quarter**: with a shortfall to plan for (a charge is
  triggered), every quarter at or below the plan's price limit for taking
  the house from the grid (the lowest charge price after the losses in and
  out) is taken from the grid - also where no requirement needs it and
  where the sun is forecast to cover the house (0 kWh there) - as long as
  the battery stays under the top in every later hour, the cheapest first.
  The setpoint loop keeps the battery at 0 W, so a real surplus still
  charges it, but an unplanned load or a peak or less sun than forecast
  comes from the grid instead of out of the battery (before, cheap sunny
  quarters were left to the battery). What it keeps in the battery is counted: the charges
  get smaller. No shortfall, nothing from the grid.

## [2026.11.15] - 2026-11-07

### Fixed
- **Full charge without its balancing wait**: a session could have the
  battery full only just after its window (the last part goes slower) - the
  window had run out, and the "don't hold again right away" flag of the day
  before's timed-out hold kept it from balancing; it charged again and
  planned yet another full charge. Now:
  - a session is planned half an hour longer for the slower last part;
  - a session whose window runs out at 95 % or more charges on to full
    (at most an hour), then holds;
  - a charging session starting clears that flag - it earns a clean
    attempt at the balancing wait.
- **Battery forecast dip over the balancing wait**: over the planned hold
  the forecast was set to exactly 100 %, also where the forecast before
  clipping was already above it (the session's kWh on a battery fuller
  than planned). Clipping it at 100 % afterwards turned that into a drop of
  the overshoot and a jump back. Over the hold it's
  now at least 100 %, so the line stays at the top.

## [2026.11.14] - 2026-11-06

### Full charge (balancing)
- **The balancing wait is planned with the charge**: a full charge's grid
  session is one stretch of charge quarters with the "Full charge max
  hold" right after it - a 1-hour charge with a 2-hour hold needs a 3-hour
  stretch. Chosen on the charge at the buy price plus the house's usage
  over the hold at the buy price (the house runs on the grid while the
  battery is held full). The hold could otherwise fall in prices rising to
  the evening peak, just because the cheapest charge quarters came right
  before it. Up to now the session could be split over the
  cheapest quarters in blocks.
- The Buy block on the card: "then balancing at 100 % until ... at the
  latest"; the forecast holds the battery at 100 % over the planned hold.

## [2026.11.13] - 2026-11-06

### Heat pump - floor control
- **The Qube as a device** (new, optional, the floor control page in
  Configure): its heat pump status and three-way valve sensors are found by
  themselves (translation keys `status_heatpump`, `threeway_valve_status`).
  Only the minutes it really heats the floor count for learning the floor
  and checking the return setpoint: status *heating*, valve on CH, from 3
  minutes after the compressor got there. With a low return setpoint a Qube
  heats a few minutes and then waits while heat demand stays on and the pump
  runs - those waits counted as running with 0 kW, and a hot water run
  inside a heating run counted too.
- Once hours come with the status, the floor's emission model is learned
  from those only - the older hours had the waits and hot water in them
  (it starts counting again).

### Diagnostics
- **The floor's learning hours** (`floor_records`): every hour the heat
  pump ran for the floor, with its averages of supply, return, thermal
  power, room and running seconds - what floor control's emission model
  (U) is fitted on - so a model that keeps a large error can be checked
  hour by hour.

## [2026.11.12] - 2026-11-06

### Heat pump - the house hour by hour
- **Self-check cross-validated**: the newest 14 heating days split into 3
  groups (spread over time), each played with a model fitted on all other
  hours - it never saw those days. Up to now the check used a model of
  only the hours before those two weeks, and early in the season there was
  hardly any heating in them (the check then failed on a model that had
  barely seen the heat pump run).
  The gate stays the same (10 days, 90 % of the pattern's error, 0.6 °C).
- **Drift guard**: the newest 4 heating days are also played with a model
  of only the hours before them; no better than the usual pattern there,
  or the room more than 1 °C off, and the model doesn't pass - the battery
  planning keeps the pattern until it settles (`review.recent`, a line on
  the heat pump card).
- The model learns again right away with this version.

## [2026.11.11] - 2026-11-06

### Heat pump - the house hour by hour
- **Learns again right away** when what the house model is built from
  changes - the indoor sensor, the heat meter, the total electricity meter,
  the COP sensor, or a new version of the model - instead of the next day.

## [2026.11.10] - 2026-11-06

### Heat pump - the house hour by hour
- **The heat meter** (new, optional, heat pump page in Configure, separate
  metering): the heat pump's heat meter (heating and hot water together,
  e.g. the Qube's `energy_total_thermic`) and the meter of all its
  electricity. The house model then counts the heat that really went into
  the house - each hour's heat by the heating's share of the electricity,
  so hot water is taken off - and the COP comes from the meters, hour by
  hour, without needing whole running hours (with only a COP sensor it
  can take weeks to collect enough of those).
- **The floor's delay chosen on a whole day**: 2026.11.9 let it go up to
  24 h, but the fit kept picking 2 h - it chose on the step of one hour,
  where the temperature moves hundredths of a degree and the noise wins.
  Now the delay whose model plays the last 10 heating days again best (the
  indoor temperature over the whole day, with the measured heat) is taken;
  `model.day_error_c` shows that error. The model stays in shadow until the
  self-check passes.
- **The house's own electricity as heat**: nearly all the household's
  electricity ends up as heat indoors (ironing, cooking, appliances). The
  model gets it as an input of its own (`model.kg`, degC per kWh): the
  household usage from the Energy dashboard minus the heat pump and the
  car, per hour. For the forecast the usual amount per hour of the day
  (the last 14 days, `gains_profile`).
- **One-hour jumps of the room left out**: an hour far off the fit (4x the
  robust spread) - the room jumping a few degrees while ironing and
  falling back right after - is left out and the fit done again
  (`model.spikes_left_out`); the self-check and the choice of the delay
  compare with the room's trend (the median of each hour and its
  neighbours), not with a one-hour jump.

## [2026.11.9] - 2026-11-05

### Heat pump - the house hour by hour
- **The floor's delay over far more hours.** The house model now looks 36
  hours back at the heat put in (up to now 12) and tries time constants up
  to 24 hours (up to now 6). A concrete floor heated in a block of a few
  hours gives that heat off over many hours; with the shorter delay the
  self-check's day simulation could drift well beyond the 0.6 degC allowed. The fit still picks the best one itself;
  the model stays in shadow until the self-check passes.
- **Why there is no COP model**: `house_model.cop_check` in the diagnostics
  counts the COP sensor's hours that fell out (no outdoor temperature,
  hardly any heating - hot water or standby -, a COP outside 1-10, not
  running the whole hour) and the hours used, against the 48 needed.

## [2026.11.8] - 2026-11-05

### Savings card - the battery's stock
- **Energy put in the battery counts on the day it comes out, at what it
  cost to put in.** Up to now a day the battery was filled for the next day
  showed as a loss (with several kWh more in the battery at the end of the
  day) and the day it was used as a big saving.
  The integration now keeps what's in the battery (state of charge x
  capacity) and what it cost: grid charging at the buy price incl of that
  quarter, solar at the bare sell price of that quarter (what it would have
  brought in without the battery - the missed sale and the stock cancel
  out, nothing counts twice). What comes out goes at the average of what's
  in it, losses included. A day's saving gets the change of the stock.
- The card shows it in the **with ESS Manager** box ("naar de accu" / "uit
  de accu") and below the chart "In de accu: 25,0 kWh · gem. EUR 0,284/kWh".
- The **Savings this month** sensor counts it too; its attribute has
  `stock` (kWh, value, avg) and per day a 10th value, the stock's change.
- Needs the state of charge sensor's 5-minute statistics (state_class
  measurement); without them the days stay as before. The days stored
  before are worked out again as far as the recorder still has them.

## [2026.11.7] - 2026-11-03

### Victron EV charging station - "full by" charges calm by preference
- The current is now the **lowest that costs at most 2 ct/kWh more** than
  the cheapest plan (up to now: the cheapest, of equal cost the lowest).
  For a night charge that's typically 6 A instead of 16 A for a few cents
  more. Where calm charging needs really dear
  quarters (a peak, a short night) it's still the faster current, and when
  the calm one doesn't make it in time a higher one, as before.
- Dear quarters still come out of the house battery when refilling it
  later is cheaper - the cost comparison includes them.
- The card's preview follows the same rule; "Snelheid" now reads
  "rustig waar het weinig kost".
- Laid down in a test: with the house battery taking the evening peak the
  car no longer has to be squeezed into the few cheap hours - 10 kWh by
  02:00 is 7 A out of the battery 18:00-21:15, then the grid 22:00-01:00
  (EUR 2.38), where the grid alone needs 11 A (EUR 2.48).

### EV card - state of charge and target
- **The state of charge stops at the target** (and the target at the state
  of charge): to set a higher state of charge, raise the target first. Up
  to now sliding the state of charge above the target pushed the target up
  with it, and it stayed there when the state of charge came back - a
  target of 89% nobody had chosen. In the plugged-in car's panel and in a
  planned session's panel.

## [2026.11.6] - 2026-11-03

### Victron EV charging station
- **A grid window now really starts the charge.** A new target for the
  charger (a grid window starting, a new choice) is checked against the
  charger as a whole: mode, current and start. Up to now only the values
  that changed were sent - start had been switched on in Auto mode before
  the window, so when the window put the charger on Manual it stood on
  "waiting for start" and start wasn't sent again. While the target stays
  the same, a change made on the charger itself (stopped by hand) is still
  left alone.

### EV card - the plugged-in car's panel
- **The right day after midnight.** "Tomorrow" chosen in the evening is
  today after midnight: the panel now takes the day from the deadline
  itself (up to now it showed the day after - Wednesday instead of Tuesday
  - and its preview planned for that day; saving would have moved the
  deadline a day).
- **The integration's own plan** while the panel shows the car's choice
  unchanged, with the **charge plan** (prices, windows, kWh and price per
  window, cost) as in a planned session's panel; changed, the card's
  preview. A battery row when quarters come out of the house battery.
- "Snelheid (zelf gekozen)" is now "Snelheid (goedkoopst)": it's the
  current that costs least, not one you picked.
- The charger's session on the Status sensor's `ev` attribute has
  `window_kwh`, `window_cost`, `battery_window_kwh`, `battery_window_cost`,
  `cost` and `grid_kw`.

## [2026.11.5] - 2026-11-02

### EV card - the charge plan of a "full by"
- **Charge plan in the session's panel**: a timeline from the start to the
  deadline with the price per quarter, the charge windows on it (blue =
  grid, green = house battery, yellow line = full by), and per window the
  time, the current, the kWh and the average price, with the estimated
  cost. Opened unchanged, a saved session shows the integration's own plan
  (up to now the panel showed the card's own sum, which could differ - 15 A
  done 02:40 on the card, 14 A in two blocks in the integration); changed,
  the card's preview, marked as such.
- **The session's line** shows its first charge window (23:45 → 05:07)
  instead of the plug-in time (18:00 → 05:07), with the number of blocks.
- The card's sums use the prices incl taxes once they're known, like the
  planning does.
- The `full_by` of a session on the Status sensor's `ev` attribute has per
  window the kWh and the cost (`window_kwh`, `window_cost`,
  `battery_window_kwh`, `battery_window_cost`), and `solar_kwh`,
  `grid_kwh`, `battery_kwh`, `cost`, `grid_kw`, `ready_by`, `end`.

## [2026.11.4] - 2026-11-02

### Victron EV charging station - "full by"
- **Dear quarters out of the house battery.** Per quarter the car's energy
  can now also come out of the house battery, at what it costs to fill it
  up again: the cheapest price after that quarter / the charge x discharge
  efficiency. Where that beats the grid at that moment (an evening peak
  when the night is too short), the car charges from the battery - the
  charger on Manual, the grid setpoint not raised - and the battery
  forecast counts it as usage, so the charge plan fills the battery up in
  the cheapest hours. Within what the battery can give without going below
  its minimum + Safety buffer on the house alone until the deadline, and
  only where its max discharge speed next to the house covers the car's
  power. Shown in green on the EV card.
- **The current that costs least**, not the lowest that makes it: a faster
  charge can fit in the cheap quarters where a slow one needs dear ones.
  Of equal cost (e.g. flat prices) still the lowest - a calm charge. Also
  in the card's own preview.
- The car's prices are now the buy prices incl taxes when those are set.

## [2026.11.3] - 2026-11-02

### Solar export
- **Only when the sun alone fills the battery - over the max SOC.** Solar
  export now needs the forecast without any plan (just solar and usage) to
  take the battery over the max SOC later today - the level that triggers
  a sale - and the price now above every price until then. Up to now it
  looked at the forecast with the plans reaching 100%, so a planned cheap
  grid charge that fills the battery could also make it export (sell the
  solar now, buy it back with that charge). ESS Manager buys and sells as
  little as it can: only the spike and negative price plans trade for
  profit. The same on the cards' "export expected".

## [2026.11.2] - 2026-11-01

### Savings card
- **The arrows sit right under the period tabs** instead of on a row of
  their own.
- The text at the bottom is just one line now: this house and its usage,
  compared with and without the battery.

## [2026.11.1] - 2026-11-01

### Savings card
- **Days filled in without the price sensor's history.** The integration
  now keeps each day's quarter prices itself (the last 14 days): a price
  sensor that's left out of the recorder (often done because of its big
  attributes) has no history, so up to now every past day was skipped.
  From today on every night's day has its prices. The days before this
  version can only be filled in when the recorder has the price sensor's
  history.
- **Why a day was skipped** is in the Savings sensor's `skipped` attribute
  (and the diagnostics): the statistics' coverage, or a quarter without a
  price.
- **Arrows to go back** a day, week, month, year or 365 days, like on the
  Energy dashboard (back as far as there are stored days). Week is now a calendar week, Monday to Sunday.
- **Day has no bars any more** - just the totals. Per hour the money goes
  out while charging and the saving comes later, when the battery is used,
  which looked like the battery costing money.
- kWh under 10 with one decimal (0,3 kWh instead of 0 kWh).

## [2026.11.0] - 2026-11-01

### Savings card
- **New card: ESS Manager - Savings** (`custom:ess-manager-savings-card`) -
  what the battery saved against the same house without one: per quarter
  the measured grid import and export against what would have gone through
  the grid without the battery (export - import + charged - discharged, per
  5 minutes), bought incl taxes and transport, sold bare. Day / week /
  month / year / 365 days (the last 365 days up to today), the saving and how much less than without, **without
  battery** and **with ESS Manager** side by side with the kWh bought and
  sold and the average price per kWh, a bar per hour / day / month (red
  below zero for a day that cost more). Losses are in it by themselves.
- From the Energy dashboard's grid and battery statistics in 5-minute steps
  and the price sensor's recorded states; every night yesterday is added,
  and at the start it looks back as far as the recorder keeps its history
  (`keep_days`, 10 days by default). Stored per day as raw sums, so the
  line incl taxes applies when shown (also to past days after it changes).
- New sensor **Savings this month** (its attributes hold the days, out of
  the recorder). Worked out in the background: it never holds up the
  planning.

### Cards
- **The status card's timeline shows House from grid and Solar export in
  their own colours** (purple / orange, as on the price and battery charts)
  instead of grey; adjustable with `grid_color` / `export_color` in the
  card editor.
- **Price card: plan labels no longer overlap** - a label pushed inwards at
  the edge ("Uit het net 00:00") was still counted where it would have
  stood, so the next one ("Geladen 11:15") could be drawn over it.

## [2026.10.44] - 2026-10-31

### Prices including taxes (planning and price card)
- **New in Configure (page 1): Prices including taxes** - no (default,
  nothing changes), entered (energy tax, purchase fee, VAT), or **learned
  from the supplier's price sensor**: every quarter the supplier's current
  price incl is noted next to the bare price, and from the last 7 days the
  line incl = a x price + b is fitted - in use once there's a day of
  quarters with enough price difference and a close fit. Works with any
  supplier sensor (EUR or ct, per quarter or hour); a change of energy tax
  or fee is followed by itself. A supplier's quarter prices are matched to
  well within a tenth of a cent.
- **Counted as from 2027**: buying at the price incl taxes (of price +
  transport tariff), selling at the bare price.
- **The price card** shows the buy prices with a solar deficit and the sell
  prices with a surplus - one kind at a time, named in the header with
  **incl** / **excl** after the price now; tap the header to switch. The
  tooltip shows both.
- **Every plan counts with them**: the low charge plan (also whether the
  house from the grid beats the battery after its losses), the sale plan,
  full-charge balancing, Solar export and the heat pump's buffer. The
  **negative price plan** triggers on the buy price incl being below the
  threshold.
- **The spike margin is the real gain per kWh** - sell price minus buy
  price / (charge x discharge efficiency) - for whether there's a spike, a
  later recharge, the top-up's price cap and the sale's price floor (also
  without prices incl: then with the bare prices; up to now the margin was
  the plain price difference, so with 90% / 90% a spike now needs a bit
  more difference).
- Two leftovers of the Dutch translation: the price card's legend ("Laden
  gepland" / "Verkoop gepland") and the status card's block names.

### Tests
- **Regression tests on real situations, kept off GitHub.** Moments from
  real installations (prices, forecasts, battery level and settings only -
  no entity ids, names or location) are replayed as a full cycle and
  compared with what the cycle decided before: status, action, setpoint,
  every plan and the battery forecasts. They live in `tests/private/`,
  which is in `.gitignore` - a safety net for the coming refactoring, where
  nothing may change.

### A battery sensor that stops updating
- **Standby instead of steering on a stale value.** An integration that
  loses its connection often keeps the sensor's last value instead of
  making it unavailable. Now: the battery SOC with no new report for more
  than 10 minutes, or the battery's power for more than 2 minutes while
  the setpoint follows it (House from grid / Solar export), counts as
  stopped - only for a sensor that's seen reporting the same value again
  (so it reports regularly; one that only reports changes can stand still
  for hours). In the 15-second loop also: the setpoint changed 4 times in
  a row and the battery's power stayed exactly the same (at least 50 W).
  Meanwhile the Status is **Standby** (direct control idles, and so does an
  automation that follows the Status) and a notice in Settings > Repairs
  names the sensor. It resumes by itself as soon as the sensor updates
  again. In the diagnostics: `coordinator.sensor_watch`.

### Dutch
- **The setup and Configure screens in Dutch** (`translations/nl.json`):
  every step, field, help text, option, Problems notice and phone message,
  with the Home Assistant language set to Dutch. Entity names and sensor
  states stay English, so automations that check a state like
  `House from grid` keep working in every language.
- **The status card shows the status in Dutch** ("Huis uit het net",
  "Teruglevering", "Laden (negatieve prijs)", ...) - only the text on the
  card; the sensor's state itself doesn't change.
- **The last English labels on the cards** translated: Sell / Buy / Spike
  on the plan chips and in the card editor's colour fields ("Verkoop",
  "Laden", "Piek").

### Performance (for a Raspberry Pi)
- **The charge planning about 5x faster** (a cycle on a Raspberry Pi goes
  from over a second to a few tenths). Nearly
  all of it went into "does this still fit under 100% in every later
  hour", worked out over all the hours for every candidate quarter; now
  the highest level from each hour on is kept up to date as quarters are
  chosen, and what's in by a deadline is counted along instead of summed
  again every step. The plans come out exactly the same (checked on real
  situations and the full test set).
- **The Status sensor's attributes stay out of the recorder** (and the heat
  pump model's). They're ~15 KB of forecasts, plans and prices, new every
  minute; nothing reads their history (the cards only use the history of
  the battery level and the Battery action, which stay recorded). Less
  writing to the database - on a Pi's SD card that counts.
- **What a cycle costs is in the diagnostics:** `coordinator.cycle_timing`
  - the last, average and longest of the last 60 cycles in ms.

## [2026.10.43] - 2026-10-31

### Changed
- **The setpoint follows the entity's own step.** For the house from the
  grid and solar export the setpoint entity's `step` attribute is read
  (converted with the control unit): the dead band becomes the larger of
  30 W and half a step, a correction is at least one whole step, and the
  value is rounded to the step. A setpoint in whole kW used to jump between
  two values every 15 seconds (0.47 sent, 0 kept, then 1, then 0 ...); now
  it settles on the nearest kW (the battery stays within 500 W of its
  target). A fine step (W) or no step works as before.

### Removed
- **Solar export as a label only.** Without the battery's power sensor
  (battery page) Solar export can't be steered, and up to now it still
  showed as a status with nothing behind it. Now there's no Solar export
  then: the status is "Standby", the Battery action "idle", and no
  expected export is drawn on the cards. With the sensor nothing changes.

## [2026.10.42] - 2026-10-31

### Changed
- **Battery chart: fewer labels.** Blocks of the same kind less than three
  hours apart share one label ("Buy 21:30 +2", "From the grid 00:00 +2" -
  the line keeps every block's colour), and a label that would still
  overlap another one is left out instead of stacked on top of it.

## [2026.10.41] - 2026-10-31

### Added
- **The house from the grid at low prices instead of from the battery**
  (optional, on the price plans page, with the battery's power sensor and
  its direction on the page after it). Every kWh through the battery loses
  something (charge x discharge efficiency); with flat prices charging and
  then using the battery at about the same price only costs money (charging
  in the evening to cover a night at about the same price, with 81% round
  trip).
  The low charge plan now has two ways to cover a need in the same
  cheapest-first choice: a charge (price / charge efficiency per kWh into
  the battery) or taking the house from the grid in a quarter (price x
  discharge efficiency per kWh kept - no losses). Only below the lowest
  known price after the losses, only with a charge need (solar deficit),
  never so the battery would go over 100% later; a quarter is one or the
  other, and one from the grid can still become a charge when that's
  cheaper (also to lengthen a short charge block). Short solar gaps (up to
  an hour) between two such quarters come along - a 15-minute average can
  hide a peak above the sun. Status **House from grid** (action
  `grid_use`); with direct control the grid setpoint is worked out every
  minute from the battery's measured power so it settles at 0 W (never
  below idle; a car or kettle included; the sun takes it back to idle by
  itself). The forecast keeps that energy in the battery; the price card
  shows those quarters in their own colour ("From the grid"), attribute
  `grid_use` on the Status sensor.

- **Solar export is steered.** Up to now a label only. With direct control
  and the battery's power sensor (now on the battery page, used by the
  house from the grid too) the grid setpoint is worked out every minute so
  the battery keeps charging at 1000 W and the solar above that goes to the
  grid - export only, never above the idle value, nothing is bought for it.
  Before a negative price window (that plan's solar export) the battery is
  kept at 0 W, so the room stays free. Action `solar_export`; without the
  power sensor it stays idle. While either loop runs the setpoint counts as
  idle for the Status.

- **A fast loop for both (15 seconds).** While the house is taken from the
  grid or solar is exported, the grid setpoint follows the battery's power
  every 15 seconds, between the minute cycles (which stay as they are -
  nothing else is worked out in the fast loop). Each step corrects 60% of
  the battery's deviation, so a sensor that lags a little doesn't make it
  overshoot; a step right after the minute cycle is skipped.

- **Both on the cards.** The house from the grid in purple, solar export in
  orange, on both charts: planned / expected ahead (price chart: blocks
  with a label, the expected export with a dashed line; battery chart: the
  forecast line in that colour, a label for stretches of 45 minutes or
  more, a line in the tooltip) and afterwards when they ran (from the
  Battery action, which now has the states `grid_use` and `solar_export` -
  the latter only when it's really steered). Expected export: the Status
  rule on the forecast (attribute `solar_export_expected`). Two new colour
  options on both cards (House from the grid, Solar export).

### Removed
- **The status "Grid usage".** A label only (the setpoint stayed at idle)
  for a battery within 1 kWh of the low threshold while a planned charge
  was still ahead - meant for waiting on a cheaper valley instead of buying
  now. That's now planned properly (the house from the grid at low prices,
  "House from grid"), so in that situation the status is simply "Standby".
  An automation that listens for "Grid usage" can drop it (it's gone from
  `dashboard/automation_example.yaml` too).

### Changed
- **Efficiency with the Energy dashboard.** Its usage is worked out from the
  grid, solar and battery meters, so the inverter's losses are already in
  it: the forecast now takes the house's solar and usage as they are
  instead of applying the efficiencies on top again. A grid charge (the
  grid's own part), a sale and the new threshold still count them. With a
  consumption sensor nothing changes.

## [2026.10.40] - 2026-10-31

### Added
- **A charging car doesn't eat the battery's grid charge (charger without
  Victron).** With direct control, while the house battery charges from
  the grid the setpoint sent now goes up by what the car takes (its power
  sensor), like the Victron charger's grid windows already did. Up to now
  the grid only gave the planned speed: at night (1.5 kW limit) a car
  taking 3 kW meant the battery was discharging into the car while the
  status said charging. The battery forecast leaves the car's energy out
  for the rest of that running charge.

### Changed
- **Low charge: what's needed after the known prices is bought now where it
  fits.** Up to now that part waited for the prices to come in, so a
  battery that only drains for days (little sun, car sessions) got just
  enough each day to reach midnight and ran low. Now it's a part due by the
  end of the known prices, bought as far as it fits under 100%, so the
  battery stays well above the minimum while it drains.
- **Never stretched into the expensive hours for it.** Parts only needed
  "where it fits" - these, later dips, the buffer of a follow-up charge -
  only go in quarters at most the average buy price of the known quarters;
  a block of only such parts that would have to be lengthened to the
  Minimum charge duration into dearer quarters is left out instead.

## [2026.10.39] - 2026-10-30

### Added
- **Maximum return setpoint for floor control.** A new number **Floor
  control maximum return setpoint** (20-35 degC in steps of 0.5, default
  35, also on the Floor tab of the heat pump card; hidden while floor
  control isn't set up). The return setpoint floor control writes never
  goes above it - not for more power, not for the comfort safety net
  ("never below the setpoint it had before"), and not for the old setpoint
  it hands back when it stops. For a floor whose pipes take less, like PVC.

## [2026.10.38] - 2026-10-30

### Changed
- **Heat demand from the heat pump's heat demand switch.** With floor
  control set up, the heat demand per day (a cool day without demand isn't
  fitted) now comes from its heat demand switch instead of the thermostat's
  hvac_action: the heat pump heats only while that switch is on - hot water
  and cooling run outside it - so it works for any heat pump without its
  own sensors. A thermostat that doesn't show its demand could otherwise
  leave most days - the coldest among them - out of the fit. Switching source clears the old demand hours once; the
  recorder's last ~10 days refill them. Without floor control: the
  thermostat, as before.
- **Floor control: hot water isn't the floor's heat.** While the heat
  demand switch is off the heat pump makes hot water (its circulation pump
  can run too): those minutes are no longer learned as running hours (the
  hot supply water spoiled the floor's emission model), their heat isn't
  counted as delivered to the floor or in the floor's COP.

### Fixed
- **COP model far too low.** It was fitted on the COP sensor's hourly mean,
  and a COP sensor reads 0 while the heat pump is off: an hour it ran for
  26 minutes at COP 4.3 counted as 1.9, so the model came out far too low. Now only
  hours the sensor never dropped below 1 (the hourly minimum) count; with
  fewer than 48 there's no COP model yet and floor control uses its
  measured heat / electricity.
- **Indoor reference from the cool days.** The heat loss follows indoor -
  outdoor around the usual indoor temperature, which was taken over all
  days - so a summer-warm house set it (far above its winter temperature).
  Now the cool days,
  as the code's own description already said.
- **Forecast check: no usage days with a young history.** A test day was
  dropped completely as soon as one of the three methods couldn't be made
  for it - and the level method needs 90 % of the 6 lookback weeks before
  the day complete in the statistics. With less than about 6 weeks of
  history (a new installation, or a battery or meter added to the Energy
  dashboard recently) every day fell out, so the card showed solar but no
  usage at all. Now a day counts as soon as the plain average can be made
  (the weighted one comes along); the level method is counted on its own
  days and is only chosen with at least 14 of them, compared with the
  average on the days both have. Nothing changes once the history is long
  enough.

## [2026.10.37] - 2026-10-30

### Added
- **The 09:00 question also without the Victron charger.** With only energy
  and power sensors, the phones picked under "Phones to ask on" now also get
  "A charging session is planned today at 18:00 - still right?".
- **A finished session stays on the card as "completed"**, with the energy
  that went in, for 6 hours after the car is unplugged (Victron charger) or
  after the charging stopped (sensors only). Up to now it was gone right
  away.

### Changed
- **"No" on the 09:00 question switches the session off** instead of
  removing it: it stays on the card with its tick off.

### Fixed
- **Victron EV charger: a session only starts when the car really charges.**
  Right after plugging in the charger passes "waiting for start" and
  sometimes "charged" before it starts charging - that "charged" ended a
  planned session it had just taken over. Now a session starts when the
  Status is "charging" and power goes in; until then it's plugged in, and
  "charged" doesn't end it. Unplugged without ever charging it wasn't a
  session: no plug-in log entry, and the planned sessions it took over come
  back. The state-of-charge correction only measures charges that really
  started.

## [2026.10.36] - 2026-10-27

### Added
- **A charge efficiency per car** (%, default 90), on the cars page of the
  settings. It's what reaches the car's battery of the energy the charger
  delivers: the energy a state of charge needs is divided by it, so the
  plan, the forecast and the card count what comes from the house battery
  or the grid (40 -> 80% of 60 kWh = 24 kWh into the car = 26.7 kWh at
  90%). Cars set up before have 90% too. The state-of-charge correction
  learned from finished charges is now measured on top of it.
- **Change a car** on the cars page: pick one to change its battery size,
  target or charge efficiency (up to now a car could only be added or
  removed).

## [2026.10.35] - 2026-10-27

### Added
- **Victron EV charger: a state-of-charge correction per car, learned from
  finished charges.** A charge with a state of charge you gave that the car
  finishes while still plugged in (the charger says "charged", or it's
  switched on but nothing has gone in for 15 minutes) compares the energy
  that really went in with what the state of charge said. From three such
  charges on, the energy charged over the energy planned in the car's last
  ten is its correction factor (0.7-1.5), and every state-of-charge sum for
  that car uses it (energy needed, end time, "full by", forecast, the
  card's sliders). Charges under 3 kWh don't count, nor ones more than 25%
  off the car's long-term average (outside 0.6-1.6 before there is one).
  The EV card shows the factor per car, the diagnostics the last samples.

### Fixed
- **A session added while a car is plugged in no longer counts on top of
  it.** One charger, one car at a time: a session that starts before the
  plugged-in car is done now waits for it - it stays on the card ("waits for
  the plugged-in car - counts from 15:15") and counts in the forecast only
  from that car's end on. Up to now it was counted on top of the running
  charge (the house forecast saw twice the car's power) and dropped two
  hours past its start. It now stays while the car is plugged in, and when
  the car is unplugged it starts then, so the next car takes it over.

## [2026.10.34] - 2026-10-27

### Fixed
- **The rest of a charge in blocks no longer forces an early block for a
  dip that only reaches into the Safety buffer.** After the first block of
  a charge in several blocks, dips count from min SOC + Safety buffer until
  its last block (so the rest isn't dropped). A dip that only went into the
  buffer - a fraction of a kWh, still well above min SOC - had to be bought
  before it, which with the minimum charge duration could become a whole
  early block at a dearer price than the same afternoon's charge. Now only what keeps the dip at
  min SOC itself is due before the dip; the buffer part comes with the next
  charge, in its cheaper quarters, before the end of the known prices - and
  isn't bought at all when it doesn't fit under 100% there (e.g. the sun
  fills the battery after it anyway).

## [2026.10.33] - 2026-10-26

### Fixed
- **A scheduled full charge no longer holds the other plans back.** As
  long as a full (balancing) charge was scheduled - its first block still
  ahead - the status said "Full charge scheduled" and ESS Manager did
  nothing else: no low charge, no negative price charge, no spike plan.
  With a slow charger a full charge is spread over several sessions, and
  between them it's scheduled again, so the low charge plan could be off
  for days (a low battery with a low charge planned for tonight could skip
  it because the full charge's first block was later that night). Now:
  - the low charge plan works from the forecast with the full charge's
    quarters in it, and doesn't use those quarters itself (the battery
    charges once), so it only buys what the full charge doesn't bring in
    in time - nothing is bought twice;
  - a low charge, negative price or spike plan whose window is now goes
    ahead; "Full charge scheduled" only with nothing else going on. A full
    charge that's charging or balancing still comes first;
  - no max SOC sale is planned while a full charge is due (that surplus is
    what fills the battery).
- **The battery forecast counts every block of a full charge**, not just
  the first.

### Changed
- **Status card: a full charge shows its session**, not "-> 100%": the
  energy over all its blocks and the level the battery ends at (with a
  slow charger a full charge takes several sessions). The Buy block shows
  the charge that comes first - another plan's when it starts before the
  full charge.

## [2026.10.32] - 2026-10-26

### Fixed
- **Charge planning: the cheapest quarters are no longer dropped when
  trimming.** A block shorter than the Minimum charge duration is
  lengthened into its neighbours, which can add more than needed; the
  surplus was then removed whole blocks first, most expensive first - so
  a cheap short block could go while the expensive quarters added to
  lengthen another block stayed - even the cheapest quarter of the day
  could be dropped. Now the surplus is removed in three ways (as before;
  the most expensive piece per kWh first; the piece saving the most money
  first) and the cheapest result is kept. (In 30,000 random test plans: 2,400 cheaper, 1 a fraction of a cent dearer on a tie, the rest the same.)
- **EV card: a planned "full by" session gets its own day.** Adding or
  editing a planned session with "Full by" only had a time: the day was
  always the first one after the plug-in time, so it couldn't be chosen.
  Next to the time there's now **Full on**: the plug-in day or one of the
  three after it (it moves along when the plug-in day changes). A full-by
  time before the plug-in time shows in red and isn't saved. The "planned
  to be done by ... (an hour before ...)" line now shows the day when it
  isn't today.

## [2026.10.31] - 2026-10-26

### Changed
- **Victron EV charger: no answer, no plan - nothing is started.** Up to now
  the charger was put on its Auto mode (solar surplus) while ESS Manager
  waited for an answer on the phone. Now ESS Manager doesn't touch the
  charger then. A car plugged in during a planned or predicted session
  still starts on that session's plan - and that now includes sessions
  predicted from the charging energy (up to now only the ones edited or
  added on the card or predicted from the plug-in log). A charge the
  charger starts by itself (by hand, its auto start, a schedule, its own
  Auto mode) still goes on and is forecast at its current.
- **Unplugging puts the charger back to rest** (Manual mode, charging off -
  written once), so the next car plugged in without a plan doesn't start
  charging on the setting the last session left.
- **"Full by a time": also the day after tomorrow.** The phone and the
  card ask today, tomorrow, the day after or "doesn't matter"; tomorrow and
  the day after are shown as their day of the week (*dinsdag*,
  *woensdag*). That's four buttons on the phone: an iPhone shows them all,
  Android the first three. Service `ess_manager.ev_charge_plan` takes
  `day: after`.

## [2026.10.30] - 2026-10-26

### Fixed
- **Victron EV charger: unplugging the car is recognised.** ESS Manager took
  the charger's "Connected" entity for the car being plugged in, but that's
  whether the charger itself is connected to the GX - so a car was never
  seen as unplugged (the session stayed "running", the plug-in log stayed
  empty). The car is now read from the charger's Status alone (anything but
  "disconnected" is a car). The plug-in log takes the time the Status went
  to "disconnected" as the unplug time.

## [2026.10.29] - 2026-10-26

### Changed
- **A new EV card** (replaces the old one, same card type - nothing to
  change on the dashboards). One way of charging for every session - fast,
  slow, on the sun, full by - and one panel to choose or edit it, instead
  of a session editor and a separate charge plan that overlapped. "Now"
  shows the plugged-in car: the four choices as buttons, then its progress
  and plan (a timeline of the grid windows for "full by") and "Change",
  which for fast/slow has a slider for the charging current - the end time
  follows it. "Planned" lists the predicted and added sessions, each opened
  in the same kind of panel. The result of a choice is worked out in the
  card while you slide.
- **"Full by" picks its own speed and keeps an hour to spare.** It plans to
  be done an hour before the time given, at the lowest current that still
  gets it in (sun first, the rest in the cheapest quarters) - a calm charge
  where there's time. When not even the maximum current makes it, it
  charges at the maximum right away and says, in red on the card, how far
  it gets.
- **Full by the sums no longer stops the charger.** When the energy is in
  according to the state of charge given (or the charger says "charged"),
  the charger is left as it is: the car stops by itself when it's really
  full - the sums can be a bit off.
- **A charging session is recognised two hours either side** of a planned
  one (was one): a charge up to two hours early or late belongs to it, a
  planned session stays two hours past its start, and predicted sessions
  group charges that start within two hours of each other.

### Added
- **The plug-in log** (Victron charger): every connection - car, plugged in
  and out, kWh, the way of charging, the "full by" time - kept 12 weeks.
  Once it covers the usage lookback the predictions come from it, per
  connection: two charge blocks of one "full by" are one session, and a car
  that usually stays plugged in long becomes a "full by" the usual unplug
  time.
- **Planned "full by" sessions** - on the card or predicted from the log -
  forecast with their own plan. Plugging in during a planned session (from
  the log, edited or added) takes its plan over right away; the phone only
  asks whether it's right.
- **"On the sun" for the plugged-in car** (card and service): the charger
  on its Auto mode, the solar surplus only. The service
  `ess_manager.ev_charge_plan` also takes `target_soc` and, for fast/slow,
  `current_a`.

## [2026.10.28] - 2026-10-26

### Fixed
- **Victron EV charger: a charge started on the charger itself is left
  alone.** ESS Manager put the charger back every minute (e.g. to Auto
  while it waited for an answer - which at night means no charging), so a
  charge started by hand was stopped again. Now it sends a value only when
  its plan changes - plugging in, a choice on the phone or the card, a grid
  window starting or ending, done - and leaves what's changed on the
  charger in between. A new choice is sent again in full.
- **A charge the charger starts by itself goes on.** When the charger
  charges without a choice made yet and not on its Auto mode - started on
  the charger, by its own auto start, or a schedule - that's "now, at the
  current it's set to": ESS Manager leaves it alone and forecasts the
  session like that (the card says so). Right after plugging in the charger
  gets two minutes for its auto start before ESS Manager puts it on Auto.
  The question on the phone still comes; a choice there or on the card
  takes over.
- **The plugged-in car's session can't get lost.** Removing it on the EV
  card dropped it from the list (no Charge plan panel, nothing in the
  forecast) while the car was still plugged in. It can't be removed any
  more (unplug the car, or change its plan), and if it's missing anyway it
  comes back by itself.
- **The new EV card.** 2026.10.27 was released twice under the same
  number, so a browser that loaded the first one kept that card (without
  the Charge plan panel); the new number makes it load the new one.

## [2026.10.27] - 2026-10-25

### Added
- **Victron EV charging station.** The charger page can take a Victron EV
  charging station (a device of the Victron GX integration) instead of an
  energy and a power sensor. ESS Manager then drives it and asks on your
  phone (Companion app, buttons and a reply field) what to do when a car
  is plugged in: which car (with more than one), then as fast as possible
  (max current), slowly now (min current) or full by a time (today /
  tomorrow at an hour, or doesn't matter), and the car's state of charge.
  Full by a time charges on the sun first (the charger's Auto mode) and
  buys what the solar forecast can't deliver in the cheapest quarters
  before the deadline; during those grid windows the grid setpoint goes up
  by what the car takes, so the house battery stays out of it. Every
  answer gets the expected end time back. Until there's an answer the
  charger runs on Auto. Planned sessions the new one overlaps are dropped,
  and at 09:00 on a day with a planned session it asks whether that's
  still right (and the expected state of charge). The old setup with plain
  sensors stays as it was. The same choices are on the EV card (a Charge
  plan panel under the plugged-in car's session, service
  `ess_manager.ev_charge_plan`), for when the notification isn't
  answered - or to change the plan later.

### Changed
- **The charge and discharge speeds are grid setpoints; the max battery
  speeds are the hard limit of the battery.** With direct control the
  speed is now sent as it is (only limited to the target entity's own
  min/max), no longer cut down to the max battery speed: the inverter takes
  that much from the grid (or sends it), covers the house out of it and
  charges (discharges) the battery with the rest - at most its max, which
  the inverter limits by itself. A Charge speed above the battery's max so
  keeps the house on the grid while the battery charges at its max,
  instead of the house sharing a setpoint at the max (with an electric car
  charging, much less went into the battery). Applies to all four speeds
  and the night speeds.
- **The night speeds are a limit.** Between 22:00 and 07:00 a speed above
  the night speed is lowered to it, a lower one stays as it is - normal,
  negative-price, spike and full charge, in the plans and in the setpoint
  sent. Up to now the night speeds replaced every other speed, also a
  lower one (a negative-price charge speed of 3 kW went at a 6 kW night
  speed at night).

### Fixed
- **Sales are sized at what the battery can deliver.** The high discharge,
  spike and negative-price sales counted with the full Discharge speed,
  also when that is above the max battery discharge speed - so their
  blocks were too short and sold less than planned. The battery side
  (sale plus house) is now capped at the max; the charges already were.
  The negative-price plan's sale takes the house out of the max as well
  (from the usage forecast before its charge).

## [2026.10.26] - 2026-10-25

### Fixed
- **Cards on a summer-time change day: the day starts at midnight again.**
  The cards worked out today's midnight from the clock time, which on the
  day summer time ends (or starts) lands an hour off once the clocks have
  changed. So all of that day the price card showed the prices an hour
  late, and the battery card had no measured solar and usage left of
  "now" (and missed the first hour of the SOC history).

## [2026.10.25] - 2026-10-25

### Fixed
- **Summer-time change days: the plans no longer run an hour off.** On the
  day summer time ends the price list has 100 quarters (the hour
  02:00-03:00 comes twice), but ESS Manager counted the current quarter
  from the clock (hour x 4 + minute / 15) - so from 03:00 it was an hour
  behind the price list: a block planned in a cheap quarter ran, and showed
  on the card, an hour later - with a cheap quarter just before the
  evening peak, in the peak itself. On the day summer time starts (92
  quarters) the other way round. Now the current quarter is the real time
  since midnight, and so are the times the cards show, the solar forecast
  per hour, the charge speeds per quarter and the night limit; the spike
  plan and "Solar export" take today's real length.
- **Floor control: the thermostat switched off means no heating, also in
  the stage "full".** Up to now ESS Manager kept heating on the
  thermostat's temperature when its mode was set to off. Now the heat pump
  goes back to the thermostat (heat demand follows its helper, which is
  off) and the return setpoint returns to its old value; the Floor tab
  says it waits for the thermostat to be switched on again.

## [2026.10.24] - 2026-10-24

### Fixed
- **Floor control: a cooling thermostat left on "cool" all year no longer
  counts as cooling.** Up to now any state but "off" of the cooling
  thermostat meant cooling, so with it on "cool" and a high setpoint (idle)
  floor control stood aside in the middle of the heating season. Now it
  counts while it calls for cooling (its action is "cooling") - or while
  the changeover switch is on, as before.

## [2026.10.23] - 2026-10-23

### Added
- **Floor control.** ESS Manager can heat the floor itself instead of a
  thermostat switching on and off (which overshoots: the floor still holds
  hours of heat when the room reaches its setpoint). The hour-by-hour house
  model plans the heat per hour; ESS Manager turns it into the heat pump's
  return setpoint (from the floor's learned heat output, kW per °C of mean
  water temperature above the room or the screed) and heat demand on/off
  (heat owed vs delivered, 45 min minimum run / 20 min off, comfort limits
  at 1 and 1.5 °C). Three stages on the heat pump card's new tab **Floor**
  (select **Floor control**): watch (learn, nothing changes), return
  setpoint (the thermostat still switches) and full - each only once the one
  before has proven itself (the floor's output learned; the heat pump
  following the setpoints for 24 running hours and the house model's
  self-check). Supply/return samples only count with the circulation pump
  running and settled; an optional floor sensor in the screed is used as
  the reference. The thermostat (a generic_thermostat on a helper switch)
  stays where the wanted temperature is set; a fallback automation copies
  its helper to the heat pump whenever the new sensor **Floor control
  stage** isn't "full" (also while ESS Manager is stopped). Going back a
  stage, unloading or stopping hands the heat pump back (return setpoint
  restored, heat demand as the thermostat wants). Set up on a new
  Configure page after the heat pump page; see the README.
  **Cooling:** with the changeover switch and/or the cooling thermostat
  chosen, floor control steps aside while the heat pump cools (the heat
  demand switch is the cooling's then): the return setpoint back once, the
  heat demand never touched, nothing learned, stage **cooling**. The
  README's fallback automation (now in the format for the automation
  editor's YAML mode) also leaves the switch alone while cooling.
- **Problem notices in Settings > Repairs**, raised once a problem has
  lasted a while and removed by themselves when it's over:
  - the setpoint can't be sent (direct control on; the target is gone,
    unavailable or the call fails) - after 5 minutes;
  - planning paused because the battery SOC or price sensor has no usable
    value (or no prices for today) - after 15 minutes;
  - a solar forecast sensor has no readable forecast attribute - after 15
    minutes;
  - even with the plans the battery is expected below its minimum within
    the next 24 priced hours inside the planning horizon - after 30 minutes.
  What's going on right now is in the diagnostics (`problems`).
- **Heat pump card, Indoor tab: the measured heating per hour.** Left of
  "now" the heating electricity of the last 24 complete hours (from the
  heating meters) as solid bars, next to the expected hours (lighter) on
  the right - so the model's hours can be compared with what really
  happened.

### Fixed
- Direct control: a target that came back (after being unavailable) still
  holding the right value kept its old error until the next real send; the
  error now clears as soon as the target is there with the value.
- A solar forecast sensor whose `detailedHourly` / `forecast` attribute is
  just empty for now (a Solcast day sensor without data yet) no longer gets
  the "can't read" warning.

## [2026.10.22] - 2026-10-22

### Added
- **Forecast check.** Once a day from the statistics: how good the usage
  and solar forecasts were, on a new card **ESS Manager - Forecast check**
  (Overview / Per day / Methods) and in the Status sensor's attribute
  `forecast_check`.
  - Household usage (without heat pump and car) is recalculated for the
    last 8 weeks and three forecasts are tested: the plain average, recent
    weeks weighing more, and the pattern of the lookback weeks with the
    level of the last week (limited to 0.80-1.25; fresh every day, so it
    fades to 1 as the average catches up and doesn't overshoot). The best
    one is used for the planning - only when it beat the plain average by
    5 % over at least 14 days.
  - Solar: each day's forecast is stored at the day's first cycle and
    compared with the measured production (Energy dashboard).
  - **Safety buffer advice** (new sensor): the smallest buffer that would
    have covered 95 % of the last 28 days' shortfalls (usage above, solar
    below the forecast since midnight; the car left out), 2-30 %, once 14
    days are measured.
  - **Automatic safety buffer** (new switch, also on the card, off by
    default): the plans use the advice instead of the Safety buffer
    number, approached by at most 2 %-points a day; the number itself is
    never changed and is used until there's an advice.
- **Download diagnostics.** Settings > Devices & services > ESS Manager >
  three dots > Download diagnostics: one JSON file with the version, the
  Configure settings, the number entities and switches, every configured
  entity as the integration sees it (price lists whole, a solar forecast
  sensor as the format recognised plus the kWh per hour read from it, long
  attributes summarised, missing entities marked), the last result
  (forecasts, plans, control, night limit, heat pump, EV) and the decision
  history. Replaces copying YAML out of Developer tools. Nothing to set up.
- **Decision history** (in the diagnostics): every change of the last 24
  hours in battery action, setpoint, status or control error - including a
  fail-safe idle when an update fails - with time, SOC and price. One entry
  per change, not per cycle; kept in memory (empty after a restart).

## [2026.10.21] - 2026-10-21

### Added
- **Helios Forecast as solar forecast.** Besides Solcast's `detailedHourly`,
  a solar forecast sensor may now be Helios Forecast's "Power now" sensor:
  its `forecast` attribute (one point per quarter hour in W, from midnight
  today through seven days ahead) is turned into kWh per hour - the mean
  of each hour's quarters / 1000 - and used exactly like Solcast's hours.
  No setting: each sensor's format is recognised by itself, Solcast keeps
  working as before and both can be mixed. One Helios sensor covers the
  whole 121-hour horizon.
- **Several solar forecast sensors for the same hours are added up.** Up to
  now the last sensor won for an hour - fine for Solcast's day sensors,
  which each cover their own day (they still simply follow on), but Helios
  set up once per roof plane gives one sensor per plane for the same
  hours, and only one plane counted. Now the planes are summed.
- A solar forecast sensor that's available but has neither format (picked
  by mistake, or its integration changed) is logged once as a warning
  instead of silently counting as no sun.

## [2026.10.20] - 2026-10-20

### Changed
- **Heavy calculations run off Home Assistant's event loop.** The heat-pump
  model (the daily fit, the hourly model and its plans) and the battery
  plans (full charge, negative price, spike, low charge, high discharge,
  card plans) now run in a worker thread every cycle, so a slow
  calculation on a Raspberry Pi no longer holds up the rest of Home
  Assistant (no more "detected blocking call"/"took a long time" warnings
  from this integration). Results are the same; only where they are
  computed changed. Sending the setpoint and setting the thermostat stay on
  the event loop.
- **One cycle a minute instead of every 30 seconds**, plus a cycle right at
  every quarter boundary (:00:02, :15:02, :30:02, :45:02). Plans work in
  quarters, so blocks, negative-price and spike quarters and the night
  limit at 07:00/22:00 still start and stop on time; since every cycle
  restarts the one-minute timer, the loop settles on that second of every
  minute. Half the CPU load; a setting changed on the card still replans
  at once. Cycles never overlap (Home Assistant runs them one at a
  time): a refresh asked for while one is running waits for it.

### Fixed
- **Heat-pump model: a fit that gives no model is retried at most once an
  hour.** While there were too few heating days, the model was fitted again
  every 30-second cycle; now it waits an hour (or a new day / new data)
  before trying again.

## [2026.10.19] - 2026-10-19

### Changed
- **Low charge: aims at the lowest point of the planning horizon.** Up to
  now a charge only solved the first dip; a later, deeper one (tomorrow
  morning, the day after) got its own plan once the first was done, which
  kept the battery around the minimum. Now the goal is the lowest point in
  the horizon at minimum SOC + Safety buffer: each later dip adds its part,
  due before its own hours, and the scheduler picks the cheapest quarters
  for all of it - what the first dip needs before the first dip, the rest
  before the lowest point. Only what fits under 100% before a dip is
  bought (a sunny day that fills the battery in between moves the later
  part to after it); a dip below the surplus minimum is always met. The
  battery stays higher (more left in a power cut) and a later dip can wait
  for a cheaper valley. Plan fields `lowest_kwh`, `horizon_target_kwh`.

## [2026.10.18] - 2026-10-18

### Added
- **Night limit.** A new switch on the battery page in Configure: "Limit the
  charge/discharge speed at night (22:00-07:00)". Switched on, the next page
  asks for a night charge and a night discharge speed. Between 22:00 and
  07:00 these replace every other speed - normal, negative-price, spike and
  full charge: the charge plans count with the night speed for those
  quarters (a charge at night takes longer, 0 means no grid charging at
  night), and a sale is worked out per quarter too: at the average of the
  night speed in its night quarters and its own speed in the others - so a
  block across 07:00 or 22:00 plans exactly what is sent (the setpoint
  switches by itself at 07:00 and 22:00). The setpoint never goes above the
  night speeds at night (nor above the battery's max speeds). The Status sensor shows it as
  `night_limit`.

### Fixed
- **Direct control: a setpoint entity showing "unknown" is now written.**
  Some Modbus/MQTT number entities (a Victron grid setpoint over MQTT
  without keepalive, for one) have no value read back while writing them
  works fine; ESS Manager treated "unknown" like "unavailable" and never
  sent anything (`last_error: ... is unavailable`). Now it sends, only
  without the readback check (it isn't rewritten every cycle). An entity
  that doesn't exist at all (renamed?) gets its own message.

## [2026.10.17] - 2026-10-14

### Fixed
- **Heat pump: autumn days on which the house lived on its stored heat no
  longer teach the model that cold costs nothing.** Coming out of the
  summer the house can stay warm for weeks while it gets cool outside: the
  heat pump hardly heats, and those days made the kWh per degree colder
  about 0. A cool day on which the house cooled 0.3 °C or more from midnight
  to midnight while the heat pump heated at most 4 hours is now left out of
  the fit (and out of the correction) - the house effect already counts
  that stored heat for the coming hours. For this the journal's rows get the
  indoor temperature per day from the statistics (filled in once on the
  update).
- **Heat pump: only cool days with heat demand teach the model.** With a
  thermostat (climate entity) as the wanted temperature, its heat demand
  (hvac_action heating, else indoor below wanted) is recorded per day - from
  the recorder's history of the last ~10 days on the update, live from then
  on. A cool day on which the thermostat asked for heat less than half an
  hour (a warm house, or a holiday at 16 °C) is left out of the fit. Holiday
  days (thermostat clearly lower than usual) don't make the usual indoor
  temperature either, and a thermostat set outside its usual range is the
  house effect's reference: on holiday at 16 °C a 21 °C house coasts for a
  long time instead of looking 0.8 °C too cold.
- **Heat pump: no separate indoor sensor needed with a thermostat.** Without
  one, the thermostat's (climate entity's) own current temperature is the
  indoor temperature: for the cooling rate, the usual temperature per hour,
  the coasting days and the house effect. It has no long-term statistics,
  so its last ~10 days come from the recorder and from then on it's kept per
  hour by ESS Manager itself (60 days). A separate sensor with statistics
  still works from the first day with all its history.
- **Heat pump: heat loss by indoor - outdoor.** With the indoor temperature on
  most cool days, the energy signature's balance temperature moves with the
  indoor temperature of each day: a degree warmer inside costs the kWh per
  degree colder, without first having to set the thermostat differently for
  a while. The coming days are forecast with the usual indoor temperature of
  the last heating days, moved by how much the thermostat now differs (a
  holiday at 16 °C: about 5 degree-days a day less). Signature: the balance
  temperature "at X °C indoor" and a tile "A degree warmer inside". Without
  indoor temperatures it works as before (with the wanted temperature).
- **Heat pump: the thermostat's wanted temperature per day from its
  history** (the recorder's last ~10 days), not only recorded live.
- **Heat pump: the house hour by hour - step 1 (forecast).** Switch on "Step
  1" on the heat pump page in Configure. The model then also learns how the
  indoor temperature follows the outdoor temperature, wind, sun and the heat
  put in, with the floor's delay (its time constant found by itself), and -
  with the new optional COP sensor - what the heat pump makes of a kWh at
  which outdoor temperature. It forecasts the indoor temperature and the
  heating per hour 48 hours ahead (the heat pump emulated keeping the house
  on its usual temperature per hour). Every day it checks itself: the
  newest 14 heating days played again with their measured weather, with a
  model fitted on the days before. Only when it places the energy per hour
  clearly better than the usual hourly pattern (at most 90 % of its error)
  and follows the measured indoor temperature (within 0.6 °C) does the
  battery planning use it - and it drops back to the pattern by itself when
  that's no longer so. Each day's kWh stays the energy signature's; only
  the hours change. New card tab **Indoor**: measured and expected indoor
  temperature, the target, the heating per hour, the self-check's figures,
  COP, floor delay.
- **Heat pump: steering - step 2.** Switch on "Step 2" in Configure (needs
  step 1 and a thermostat); then the card's Indoor tab has a steering
  switch, a day and a night temperature with their times, and a buffer
  range. Steering on: ESS Manager sets the thermostat to the day/night
  temperature, and once step 1 has passed its self-check also uses the
  house as a buffer within the range - warmer in cheap or sunny hours (an
  evening boost before a cold night), cooler in the most expensive ones,
  each only when it saves at least 0.10 (a cooler window only counts the
  energy it moves to cheaper hours, being colder isn't a saving). Worked
  out once an hour with the prices, the solar surplus, the COP at each
  hour's temperature and how long the house holds its heat. A change by
  hand on the thermostat wins until the next day/night switch; switched
  off, the thermostat goes back to the plain day/night temperature once.
  New entities (shown only with both steps on): switch **Heat pump
  steering** (off by default) and numbers **Heat pump day temperature**,
  **night temperature**, **buffer range**, **day from**, **night from**.
- **Heat pump: a meter jump** (a day far off the model - six times the usual
  spread, at least 3 kWh and more than the model itself) is left out and the
  model fitted again without it.
- **Heat pump: not "active" on mild days only.** Besides 21 heating days it
  now needs heating days in at least 3 temperature classes of 2.5 °C (3+
  days each) - otherwise winter would be forecast from a few days around
  13 °C. The learning notice shows both.
- **Heat pump: cooling can start below 20 °C** (16 °C at the lowest, a
  degree above the balance temperature) - with passive cooling it often
  does.
- **House cooling rate from cool hours only** (outdoor 15 °C or less, 4 °C
  difference or more): summer hours (windows open, sun) made the house look
  far slower to cool than it is. The heat held per °C is only shown once the
  model is used - it leans on the kWh per degree colder.

### Changed
- Signature: days left out are grey rings, with a line saying how many and
  why; the memory table leaves them out. Model attributes `coasting_days`,
  `outlier_days`, `heating_classes`.

## [2026.10.16] - 2026-10-14

### Added
- **Heat pump: its usage forecast from the weather.** The household usage
  forecast (the same hour and weekday over the last weeks) lags behind for a
  heat pump - too low in autumn, too high in spring. Switch it on in
  Configure (price plans page); two new pages ask for the metering (separate
  sensors per mode, one total sensor, or none) and the sensors: energy,
  outdoor temperature, a weather entity for the forecast, and optionally
  wind, wind direction, indoor and wanted temperature. ESS Manager keeps a
  journal of days (filled from up to two years of long-term statistics, then
  daily), fits an energy signature every night (base, kWh per degree below a
  balance temperature it finds itself, wind, sun, cooling; recent days weigh
  more, rare frost days keep counting), corrects for the last days, and puts
  the expected energy per day into the forecast hour by hour. With its own
  metering the heat pump is taken out of the usage history (like the electric
  car). Falls back to the 6-week average with too few heating days, a poor
  fit or no weather forecast. See "Heat pump" in the README.
- **Heat pump card** (`custom:ess-manager-heatpump-card`): state and the next
  five days at the top, a notice when learning, in summer, not used or
  correcting, and three tabs - Forecast, Signature (measured days against the
  outdoor temperature with the model's line), Memory (per temperature class).
- **Heat pump: the house's own heat.** With an indoor temperature (with
  statistics) and the heat pump's own metering the model learns every day
  how fast the house cools from the hours the heat pump didn't heat - with
  wind and sun - and from that the heat the house holds (kWh per °C indoor).
  A house warmer than wanted coasts: until it's back at the wanted
  temperature (worked out with the hourly weather forecast) only the base is
  forecast, at most the heat it holds - out of the summer into a sudden cold
  autumn, the battery no longer expects heating that won't come. A colder
  house needs that heat extra in the first hours. The card shows it as a
  notice and two tiles on Signature (heat held, cooling rate / time
  constant); the attributes `thermal` and `house`.
- **Heat pump: a heating schedule is understood.** The house is compared with
  its usual indoor temperature at this hour (the last 14 heating days), not
  with the wanted temperature of the moment - an evening boost so the floor
  bridges the night is usual and already in the forecast's hourly pattern, so
  it no longer counts as "colder than wanted" in the evening or "warmer" at
  night. The coming days are forecast with the last week's average wanted
  temperature instead of this hour's. And when the floor measurably keeps
  giving heat longer after the heat pump stops, six hours instead of three
  count as heating while learning the cooling rate.
- **Heat pump model** diagnostic sensor, and the Status sensor's `heat_pump`
  attribute.

## [2026.10.15] - 2026-10-13

### Fixed
- **Entities unavailable after an update / restart until a manual reload.**
  When the first cycle failed at startup (the battery SOC or price sensor
  not there yet), setup was turned into a retry while the number, switch
  and sensor platforms were already set up. Home Assistant's retry then
  failed with "Config entry ... for ess_manager.number has already been
  setup!", the entities were left without a working coordinator
  (unavailable) and the plans without the number entities - so on their
  defaults (30 kWh, 7 kW, max SOC 110%), which is where the full charge
  sized for a 30 kWh battery came from. Setup no longer fails on a failed
  first cycle: the entities stay unavailable for a moment and the next cycle
  (30 s later) simply tries again.
- **No plans on half the data right after a start.** For the first 10
  minutes after a (re)start nothing is planned while a solar forecast sensor
  is unavailable or the household usage statistics can't be read yet -
  planning with "no sun" or "no usage" could start a wrong charge or sale
  right away. The entities stay unavailable meanwhile (as when the battery
  SOC or price sensor is missing, which always stops planning). After the 10
  minutes it plans with what there is, as before.

## [2026.10.14] - 2026-10-13

### Fixed
- **A running full charge showed the whole charge instead of its first
  block.** Since 2026.10.6 a full charge can be split over blocks, but when
  a session started (scheduled -> charging) the block details were dropped:
  the status card and the Charge amount sensor then showed the full amount
  (e.g. 17.2 kWh in a one-hour window that only does 1.6 kWh) and a "done"
  figure that was simply that amount minus what's still missing to 100%.
  They now show the block that runs.
- **A full charge session worked out with another capacity or max SOC is
  planned again.** Each session remembers the max-SOC level (capacity x max
  SOC) it was sized against; when that changes (a changed capacity number,
  or values that weren't there yet), the session is worked out afresh
  instead of started with the old amount - also right at its start, where a
  changed setting used to be ignored.
- **After a restart everything is planned afresh.** An update could come
  back from the reboot with a running full charge sized on the setup values
  instead of the capacity set on the number entity; only saving Configure
  made it plan again.
  Now the first cycle after a (re)start checks running windows again (the
  balancing wait at 100% carries on), a number entity whose stored value
  comes in after a cycle already ran asks for another replan, and the first
  plan logs the capacity, min/max SOC and speeds it used (INFO), so a wrong
  start shows in the log.
- **A stored full charge session from another day isn't picked up again.**
  Plans use quarter-hour numbers of the day; after a restart a stored
  session could be taken for a running one at the same time of day. Each
  session now has its own end time.

## [2026.10.13] - 2026-10-13

### Fixed
- **The second block of a split charge was often dropped.** A charge in
  several blocks fills the dip up to minimum SOC + Safety buffer, but a new
  charge only starts when the forecast drops below minimum SOC itself. After
  the first block the dip was often already above minimum SOC (only the
  buffer was still missing), so when the plan was worked out again the
  rest of the charge disappeared - and a bit more usage or less sun than
  forecast then brought the low breach back, often at a worse price. Now,
  once the first block of such a charge has run, the plan keeps counting
  from minimum SOC + buffer until its last planned block, so the rest is
  still bought (in its cheap block, just what's missing - not rounded up to
  the minimum charge target again). Also in solar deficit mode.

## [2026.10.12] - 2026-10-12

### Fixed
- **Cards still showing "Configuration error" after the app comes back.**
  The dashboard resource from 2026.10.9 had exactly the same URL as the card
  file Home Assistant loads when the page starts. When that first load
  failed (the app starting without a connection), the browser remembered the
  failure for that URL, so the resource - meant to load the cards once the
  connection is up - failed along with it. The resource now has its own URL
  (`...&resource=1`); an existing resource is updated automatically.

## [2026.10.11] - 2026-10-12

### Added
- **Electric car that charges from the home battery.** Switch it on in
  Configure (price plans page); two new pages ask for the charger's energy
  and power sensor, the minimum/maximum charging current (default 6/16 A, up
  to 75 A), the phases, whether sessions are predicted from history, and
  your cars (name, battery size, target). The charger's energy is always
  taken out of the household usage history; the car enters the 120-hour
  forecast only through its charging sessions - predicted from history
  (same weekday and hour in more than half of the lookback weeks, with the
  average energy and current, solar sessions recognised), edited, or added
  by hand. Fixed current or solar surplus only; a running session (power
  above 0) keeps its start and counts what's already charged. See
  "Electric car" in the README.
- **Electric car card** (`custom:ess-manager-ev-card`): the sessions of
  the coming five days with a checkbox each, labels (average / edited /
  manual), SOC bars for a car with a battery size, a red border for a solar
  session from history, warnings when the sun won't do it, and an edit block
  (day, start time, car, start/target SOC or energy, fixed current or solar
  surplus, the resulting end time). Services `ess_manager.ev_session_save`
  and `ess_manager.ev_session_remove`, and the Status sensor's `ev`
  attribute.

## [2026.10.10] - 2026-10-11

### Changed
- **Sales can be split over several blocks, like charges.** A sale used to
  be one window before the breach. It now goes into the priciest quarters
  before it's needed, possibly in several blocks of at least the
  **Minimum charge/sale duration** (the existing setting, renamed - one
  setting for both). Each quarter is only used as far as the forecast stays
  at or above minimum SOC + Safety buffer from then on, so a sale capped by
  a low point no longer has to choose between selling less at the best
  moment or everything at a cheaper one: it sells what fits at the best
  moment and the rest after the low point. The first block is the plan's
  window; the status card shows "+N" for the blocks after it and the charts
  draw them all, as for a charge.
- **A sale before the battery runs full has to be worth it.** The high
  discharge plan sold before the moment the forecast passes your max SOC,
  at the best price before then - even when that price was no better than
  what the sun gets for the same energy: above 100% the extra solar goes
  to the grid at that hour's price anyway - so it could sell cheaply in the
  afternoon while the evening and next morning were far dearer. Now a sale before an overflow has to earn at least 2 ct/kWh more
  than the overflow hours' price; otherwise the overflow is left to the
  grid and what's still too much is sold before the next overflow, at the
  best price until then. An expensive morning before a cheap midday overflow is still
  sold in the morning, and when the overflow hours' prices aren't known yet
  nothing changes. New Status attribute `high_discharge_plan.overflow_to_grid`
  (when, how much, at what price, and what the sale before it would have
  earned).

## [2026.10.9] - 2026-10-10

### Fixed
- **The ESS Manager cards no longer show "Configuration error" after the
  app starts.** The card file was only loaded once, when the page starts -
  before the app has a connection. When that failed (the iOS app coming
  back from the background with the network not back yet, or Home
  Assistant restarting) Home Assistant never tried again, and all ESS
  Manager cards showed "Configuration error" until the page was reloaded
  or the app restarted. The integration now also adds the card file as a
  dashboard resource (Settings > Dashboards > Resources), which Home
  Assistant loads after the connection is up. It's kept on the current
  version, never added twice (a copy you added by hand is taken over) and
  removed again when you delete the last ESS Manager installation.
  Dashboards whose resources are set in YAML aren't touched - add
  `/ess_manager/ess-manager-cards.js` there yourself as a JavaScript module.

## [2026.10.8] - 2026-10-09

### Changed
- **The solar mode only switches at 0% and 100%.** Deficit when the raw
  forecast runs empty first, surplus when it fills up past 100% first -
  and when it does neither within the 5 days (it stays between 0% and 100%
  all along), the mode now stays what it was. Until now that case always
  meant surplus, so a deficit from yesterday fell back to surplus (and the
  low surplus minimum) as soon as the forecast no longer ran all the way
  empty. The Solar mode sensor has a new `held` attribute: true while the
  previous mode is kept this way.
- **A charge for a dip in the band (deficit mode) is bought before the
  dip's lowest point.** Until now the deadline was the end of the dip, so
  part of it could be bought after the lowest point - for example the last
  1.29 kWh at 10:45 while the dip bottomed out at 08:00 and the battery was
  already climbing on the sun. Energy bought then lifts nothing; now the
  minimum + Safety buffer is really there at the lowest moment.
- **The solar mode survives a restart or an update.** It's stored with the
  plans; the first time after this update it's taken from the Solar mode
  sensor's history, so updating doesn't reset a deficit to surplus either.

### Fixed
- **Short charge blocks show blue in the Battery forecast card again.** The
  SOC line was coloured per segment between two hourly forecast points,
  judged by that segment's start time. A charge block shorter than the gap
  between two points (like a 30-minute buy at 15:00-15:30) fell between
  them and stayed green. The line is now split exactly at the start and end
  of every charge/discharge block, so each block is coloured however short
  it is.

## [2026.10.7] - 2026-10-09

### Changed
- **A low charge buys what's missing up to the minimum SOC plus the Safety
  buffer - no longer filled up to 100% at the coming peak.** Until now a
  charge that happened anyway also filled the battery to what fit under
  100% - with a slow charger that could mean twice the energy needed and
  hours of charging. Now it's what's needed (rounded up to the Minimum
  charge target), in the cheapest quarters before they're
  needed. To stay further from the minimum, raise the Safety buffer.

## [2026.10.6] - 2026-10-09

### Changed
- **Charging in the cheapest quarters, each part before it's needed.** The
  low charge plan (deficit band included) and the full charge plan no
  longer look for one long window that holds the whole amount - which
  pulled in dearer hours around a short cheap valley, and bought a deficit
  of several days in one go. Every part of the charge is now bought in the
  cheapest quarters before the moment it's needed: a dip that runs from
  tonight to the day after tomorrow gets tonight only what's needed to
  reach tomorrow's cheaper valley, the rest there. That can be several
  blocks; the plan's window is the first one, `blocks` lists them all (with
  their amounts and stop levels), and after each block the rest is planned
  again. What's only needed after the last known price is planned once the
  next prices are in. A charge goes where the battery still has room for
  it, as long as it can.
- Status card: "+2" next to the Buy block's times when there are more
  blocks (hover for when). The price and battery charts draw all blocks.
  The Charge amount sensor and the Buy block show the first block's amount.

### Added
- **Minimum charge duration** (number, 15-120 minutes in steps of 15,
  default 30): the shortest charge block, so a charge doesn't switch on and
  off every quarter.

## [2026.10.5] - 2026-10-08

### Fixed
- **Deficit mode planned nothing because of a peak that was already
  behind it.** With a nearly full battery this afternoon and a dip under the
  deficit minimum tomorrow night, "only a little fits" was measured on this
  afternoon's peak - but a charge tomorrow can't push this afternoon over
  100%. What fits is now measured
  on the highest level from the latest moment the charge could still go in,
  and the window is placed where it really fits (a charge lifts every hour
  after it, so any later peak counts).

## [2026.10.4] - 2026-10-08

### Changed
- **The charge plans take the sun and the max charge speed into account.**
  Per quarter they now work out what a grid charge really adds: the
  battery takes at most your max battery charge speed, and in a sunny hour
  the sun already charges it - with a 1.8 kW charger, 2.5 kW of sun and
  0.4 kW of house use the grid adds nothing at all. The sun only makes a
  charge window longer: it runs on until the amount is really in, and the
  cheapest window is still chosen - costed on what's really bought minus
  what would go straight back to the grid (which only costs extra with a
  transport tariff). Low charge, full charge, the spike
  top-up and the negative price charge (how much it can take in its window)
  all use it.
- Deficit mode: a dip that only reaches into the band between the two
  minimums charges just what's missing (rounded up to the Minimum charge
  target), no longer filled up to 100% at the peak (half a kWh missing could
  become a charge of several kWh). A dip below the surplus minimum still
  fills up, like any other charge.
- **The Safety buffer now works for charging too.** A low charge (and a
  deficit band charge) lifts the dip to the minimum SOC plus the Safety
  buffer instead of exactly to the minimum, so a bit more usage or less
  sun than forecast doesn't take the battery just under it. When to charge
  still follows the minimum SOC itself.
- Low charge: it stops at the forecast level at the end of its window plus
  its amount (at most 100%) - the sun during the window no longer counts
  toward the amount (it was in the forecast already) - and it's placed
  where the amount still fits in the battery. The forecast draws it with
  the same per-quarter rates (new plan attribute `grid_rates`).

## [2026.10.3] - 2026-10-08

### Fixed
- **Deficit mode charged right away at the current price** when the battery
  was just under the deficit minimum while the sun lifts it back above it
  on its own (a battery just under the minimum in the morning started a
  large charge at once, instead of in the cheap afternoon window). A
  dip in the band that's at its lowest right now needs no charge - the plan
  looks at the next dip, and charges for that one in its cheapest window.
- **A charge in a sunny window was drawn going over 100%** (and showed a
  false solar surplus). The charge stops on a battery level, and the sun
  shining during the window counts toward it - the forecast added the whole
  amount on top of the sun. It's now drawn the way it runs: the grid charges
  until the target level, then only the sun. The same for a sale (usage
  during it counts toward its target level).

### Changed
- Status `Solar export` reworked. It now shows when nothing else is going
  on, there's solar left over right now, the battery is forecast to reach
  100% later **today**, and the price now is higher than **every** price
  from now until that moment - so sending the solar to the grid now pays
  more than storing it. Before, it needed a planned sale at high SOC today
  and the battery within 1 kWh of the low threshold, and only compared with
  the price of the one quarter the forecast crossed the max SOC - so it
  hardly ever showed. Still a label only: the setpoint stays at your idle
  value. (The negative price plan's `Solar export` is unchanged.)

## [2026.10.2] - 2026-10-07

### Fixed
- Price card: the sun icon of the "Solar surplus" label sat on top of the
  text instead of in front of it.

### Changed
- Price card: where the "Solar surplus" label doesn't fit next to another
  label, the column still gets just the sun at the top (hover it for the
  label text).

## [2026.10.1] - 2026-10-07

### Added
- **Solar surplus on the price card**: a yellow column and line (and a
  "Solar surplus 14:15" label where there's room) for the hours the
  forecast expects solar to go to the grid - because the battery is full,
  or because there's more solar than your max battery charge speed. Tap it
  for the reason and roughly how many kWh. New Status attribute
  `solar_surplus` ([{start, stop, kwh, reason}]); new card option
  `surplus_color`.

### Changed
- **The forecast stops at 100%.** The battery level with the plans in it
  (`battery_forecast_adjusted`, on the battery card) no longer runs on
  above 100%: what solar would add on top goes to the grid, so after a
  full day it drains from 100%. The unclipped one is kept as
  `battery_forecast_adjusted_uncapped`.
- **The charge plan uses the clipped forecast**, so a dip after a day that
  fills the battery isn't underestimated (with a 110% max SOC by up to
  10%: that part isn't sold, and it isn't in the battery either). How much
  still fits under 100% / max SOC is still measured on the unclipped peak.
  The sale plan and the solar mode keep the unclipped forecast.
- **The negative price and spike plans use the clipped forecast too**: the
  level at the start of the negative price window, and at the spike's peak,
  is what the battery will really hold. The negative price plan also no
  longer plans to charge above 100%: with a max SOC of 110% it used to make
  room for (and count on) 10% the battery can't take.

## [2026.10.0] - 2026-10-06

### Changed
- New version numbering: **year.month.release**, like Home Assistant
  (`2026.10.0`, `2026.10.1`, ... then `2026.11.0`). HACS sees it as newer
  than 0.5.13, so updating works as usual. No functional change.

## [0.5.13] - 2026-10-06

### Changed
- **Solar deficit mode: the surplus minimum stays the hard floor.** When
  the mode switches to deficit while the battery is between the two
  minimums, it no longer starts charging right away at whatever the price
  is. A dip below the surplus minimum is charged for before the battery
  gets there, in full, as before. A dip that only reaches into the band up
  to the deficit minimum is charged in the cheapest window before the dip
  is over, and only as much as fits under 100% at the forecast peak (so a
  later solar day doesn't spill it again); if less than the Minimum charge
  target fits, nothing is charged for it now. New low charge plan
  attributes `hard_deficit_kwh`, `soft_deficit_kwh`, `soft_capped`,
  `floor_kwh`, and `soft_skipped` when a band-only dip is skipped.
- A switch between solar surplus and deficit re-plans running windows,
  like a settings change.

## [0.5.12] - 2026-10-06

### Changed
- **A settings change re-checks running windows.** Changing one of the
  integration's numbers (or saving Configure) makes the next cycle plan
  everything afresh, including a window that's already running - which is
  otherwise kept as it is until it ends. A charge started because of a
  threshold you've since changed back now stops when it's no longer needed
  (or continues, resized, when it still is). The full-charge balancing wait
  is never interrupted by it. Setting a number to the value it already has
  doesn't count as a change.
- **Spike and negative price plans only lock the window that's running.**
  Up to v0.5.11 the spike plan was fixed from the start of its cheap charge
  until its sale ended, and the negative price plan from the moment it was
  found until its charge ended. Now only the running window is kept (the
  spike charge, the spike sale, the room-making sale, the negative price
  charge); before and between them the plan is worked out again every cycle
  from the live battery level, so more usage or less solar than forecast
  resizes or moves what's still ahead.
- Spike plan: once its charge has run, a further top-up before the peak is
  only bought in quarters where the buy price is at least the spike margin
  below the peak price, and only if it's at least the Minimum charge target.
  The sale is sized on what the battery is then expected to hold at the
  peak (new attributes `topup`, `topup_price_cap`, `level_at_peak_kwh`).

## [0.5.11] - 2026-10-05

### Changed
- Status during the full-charge balancing wait (the hold at 100%): now
  `Start charge` until the setpoint readback shows the charge applied, then
  `Actief` - the same as the charging phase. Up to v0.5.10 it said
  `Start charge` for the whole hold. The battery is still told to charge
  for the whole hold (direct control unchanged), and the example
  automation only reacts to the change to `Start charge`, so nothing
  changes for it.

### Added
- Status card: the balancing wait is shown in the Buy block - a lilac bar
  from the start of the wait to the "Full charge max hold" timeout
  ("max 1 h 20 min"), and below it the cell voltage difference against the
  goal ("18 mV → < 10 mV", green once below; hover for the battery voltage
  against the target voltage). The timeline shows it in lilac.
- Battery action sensor: new state `balancing` during that wait (the
  charts count it as a charge).

## [0.5.10] - 2026-10-05

### Changed
- README: new screenshot and description of the status card (the old
  picture still showed the card from before v0.5.0).

### Added
- Status card: a **Settings** button in the header, between the Status and
  the control toggle. It opens the ESS Manager device page in Home
  Assistant, with all its numbers, switches and sensors. Written out when
  there's room, just the cog when the title would otherwise not fit; only
  shown to admins (others can't open that page).

## [0.5.9] - 2026-10-05

### Changed
- Status card: the timeline follows the card's Sell / Buy colours - the
  colour itself for a negative price charge / spike discharge, a darker
  shade of it for a normal charge / discharge (idle stays dark grey). With
  the default colours it looks nearly the same as before.

### Fixed
- Dashboard cards: a refresh (every 30 s with new data, every minute for
  the time) could scroll the whole dashboard back to the top. The cards
  now keep their frame and only replace what's inside when something
  actually changed, holding their height meanwhile - an unchanged refresh
  doesn't touch the page at all.

## [0.5.8] - 2026-10-03

### Fixed
- Dashboard cards: when the Status sensor is unavailable (ESS Manager has
  no data - right after a restart, or while its update fails) the cards
  said it was "not an ESS Manager Status sensor". They now say it has no
  data yet and where to look (Settings > System > Logs). Messages in Dutch
  or English like the rest of the cards.

### Changed
- Battery forecast and status card titles use Home Assistant's own card
  header size (24 px, or whatever your theme sets), so they match your
  other cards.
- Brighter charts: battery card - solar, usage and the dotted line without
  plans more visible, the past less dimmed; prices card - the bars outside
  the plans at 75 % instead of 60 %, the past a little less dark.

## [0.5.7] - 2026-10-03

### Changed
- Status card about 75 px lower: the control toggle sits in the header
  next to the Status (its name as a tooltip) instead of on its own row;
  the "planned · Sun ... stop" line under the bar is gone - a window that
  hasn't started shows its day before the start time, and the bar already
  shows planned / running / done (hover it for the kWh done); a little
  less space between the lines of the blocks.

## [0.5.6] - 2026-10-03

### Changed
- Status card: the Sell and Buy blocks get the same background tile as the
  spike and negative price tiles below them. On a card around 400 - 480 px
  wide the energy / SOC row inside them gets a bit smaller (below 440 px
  without the "kWh" unit) so "100 %" always fits.

## [0.5.5] - 2026-10-03

### Changed
- Prices card: always shows two whole days, today and tomorrow. Until
  tomorrow's prices are published, that half stays empty ("No prices
  yet") instead of today's prices being stretched over the full width.

### Fixed
- Status card: the target SOC of a sale or charge that hasn't started yet
  (e.g. a sale tomorrow evening) was the SOC now minus / plus the amount.
  It's now the level expected at the start of the window (from the
  forecast with the plans in it) minus / plus the amount. Once the window
  runs nothing changes - the plan's own target level was already right
  then.

## [0.5.4] - 2026-10-03

### Changed
- Battery forecast card about 20 px lower: less space between the header
  and the chart, and "now" sits beside the now line in the chart's top
  corner instead of above the chart. The chart itself keeps its height; a
  plan label steps around the "now" label.
- Battery forecast card: clearer difference before / after the planning
  horizon - the stretch from now to the horizon (what the plans cover) is
  a little brighter, everything after it a little darker.
- Prices card more compact at the top: less space between the header and
  the chart, and the row for the plan labels above the chart only when
  there are plans.
- Prices card: the dotted buy price line (and its legend item) only shows
  when it differs from the price - with the transport tariff at 0 it just
  traced the top of the bars.

### Fixed
- Prices card: with only positive prices the axis started at -0.05
  instead of 0 (and a top exactly on a step got an empty step above it).

## [0.5.3] - 2026-10-03

### Changed
- Battery forecast card: the day tiles no longer repeat the day name -
  they sit right under the chart's day labels - so they're two lines high
  now. Hovering a tile still shows the day and its battery level range.

## [0.5.2] - 2026-10-03

### Changed
- **Battery forecast card: compact day tiles.** The battery level range of
  a day is now a slim vertical bar beside the solar and usage values
  (0 - 100 % scale; hover a tile for the numbers), so the tiles are three
  lines high instead of five. On narrow cards (below 400 px) text, icons
  and the bar get a bit smaller so everything fits.

### Fixed
- Battery forecast card: the "planning horizon" label no longer lands on
  the "without grid" ring or a plan label - it moves down a line when it
  would.

## [0.5.1] - 2026-10-02

### Changed
- **New ESS Manager - Battery forecast card**, drawn by the integration
  itself (no apexcharts-card needed any more). Always whole days from
  today 00:00 (five by default): left of "now" the measured battery level
  (your SOC sensor's history, coloured by what the battery did), solar and
  household usage; right of it the battery level with the plans in it -
  green, red during a sale, blue during a charge, intense red / blue for a
  spike sale / negative price charge, with a label at each planned moment
  - the solar and usage forecast, and as a thin dotted line the battery
  level without any plan. The band is the min / max SOC, everything after
  the planning horizon is dimmed. Top right the battery level now (% and
  kWh) and "without grid": when the forecast without plans runs empty or
  full (with a ring on the 0 % / 100 % line), or "5+ days". Below the
  chart a tile per day with solar, usage and the battery level range. Tap
  (or hover) for the values at an hour. Options: title, days, height, the
  day tiles, "without grid", the dotted line, solar, usage, colours.
- **New ESS Manager - Prices card**, also drawn by the integration
  itself: bars coloured from cheap to expensive (a gradient, negative
  prices apart), the planned buy / sell moments in full colour with a
  light column, a line and a label, the rest dimmed; the past under a
  darker layer, with the plans that ran today still visible (from the
  Battery action history). Top: the price now, the buy price and the
  cheapest / most expensive moment still to come. Tap (or hover) for the
  price of a quarter. Options: title, height, cheapest / most expensive,
  the buy price line, legend, colours. The options of the apexcharts
  version are ignored.
- All three cards and their editors in Dutch and English (following Home
  Assistant's language); times, numbers and the currency follow Home
  Assistant's language, region and time zone.

### Added
- Status sensor attribute `history_today`: today's measured hours since
  midnight - household usage (the same statistics as the usage forecast)
  and solar (the Energy dashboard's solar statistics, or the solar forecast
  for those hours) - refreshed every 15 minutes. `card_entities` also
  lists the battery's SOC sensor.

### Fixed
- The status card could reload its timeline over and over when the
  device's clock ran behind Home Assistant's.

## [0.5.0] - 2026-10-02

### Added
- **Options for the ESS Manager - Battery forecast card**, in the card
  editor (or YAML): for each of its 11 items (Buy, Balancing, Sell, Solar
  export, Lower limit, Upper limit, Planning horizon, Solar, Usage, SOC,
  SOC new) whether it's drawn at all, whether it's in the legend and its
  colour (a colour picker per item), plus
  the legend as a whole, the axis titles, the height and how many hours
  ahead it shows. Everything defaults to the card as it was; only what you
  change ends up in the card's YAML. Refresh the browser once after
  updating.
- **New design for the ESS Manager - Status card**, drawn by the
  integration itself (no stack-in-card / multiple-entity-row needed any
  more). Sell and Buy side by side, each with start, stop, a bar that
  fills with the energy done (and the time left), the energy and the
  target SOC; an active spike or negative price plan shows in the block it
  drives, with a chip and an outline in its colour. Below: the spike and
  negative price status, a toggle for the control (the integration's
  Automatic control switch, or your own automation), and a slim timeline
  of the last hours in five colours. Options: title, automation, timeline
  on/off and period, colours. Texts in Dutch or English, following Home
  Assistant.
- **Battery action** sensor: what the battery is told to do right now
  (`idle`, `charge`, `discharge`, `negative_price_charge`,
  `spike_discharge`) - its history draws the status card's timeline.
- Status sensor attribute `card_plans` (the status card's Buy / Sell
  blocks); `card_entities` now also lists the Battery action sensor and
  the Automatic control switch.
- **Options for the ESS Manager - Prices card**: per item (Incl.
  transport, Buy, Sell, Solar export, Today's prices, Tomorrow's prices)
  whether it's in the legend and its colour, the price labels (lowest buy
  price, highest sell price, today's and tomorrow's min / max) on or off,
  the legend as a whole and the height.

## [0.4.4] - 2026-10-02

### Added
- **Dashboard cards built into the integration.** The battery forecast,
  price and status cards from `dashboard/` are now loaded by the
  integration itself and show up in the dashboard's "Add card" picker as
  **ESS Manager - Battery forecast**, **ESS Manager - Prices** and **ESS
  Manager - Status**. Each card only needs the Status sensor (picked
  automatically) - no more pasting YAML and replacing entity_ids. They
  look exactly like the YAML examples and still use apexcharts-card (and
  stack-in-card / multiple-entity-row for the status card) from HACS; a
  card says so when one of those is missing. Refresh the browser once
  after updating.
- Status sensor attribute `card_entities`: the entity_ids of the sensors
  the status card shows.

## [0.4.3] - 2026-09-30

### Added
- **Charge and discharge efficiency.** Two new settings on the Battery
  and system page (setup and Configure), default 100% so nothing changes
  until you set them. The battery forecast and every plan now account for
  inverter/battery losses: at 90% charge efficiency, 2.0 kWh of solar or
  grid power puts 1.8 kWh into the battery; at 90% discharge efficiency,
  0.5 kWh of usage takes 0.56 kWh out of it. Charge and sale windows are
  sized for what actually reaches or leaves the battery (so a charge
  window gets a bit longer, a sale window a bit shorter); the setpoint
  that's sent is still the configured speed.

## [0.4.2] - 2026-09-27

### Added
- **Two minimum SOCs: solar deficit and solar surplus.** "Minimum SOC"
  becomes **Minimum SOC (solar deficit)** (same entity, same value), and
  there's a new **Minimum SOC (solar surplus)**. The deficit one applies
  when the raw battery forecast (solar and usage only) runs empty before
  it would fill up past 100% within the 5-day forecast - the grid has to
  refill the battery, so you keep backup energy for a grid failure. The
  surplus one applies otherwise, and can be set close to 0: the sun
  refills the battery. A short dip followed by a climb to 100% stays
  surplus, so it doesn't trigger a useless charge. The minimum in use is
  the low threshold for every plan (charging and selling).
- **Solar mode** sensor: `Deficit` or `Surplus`, with the minimum in use,
  both minimums, and in how many hours the raw forecast runs empty or
  fills up. The Status sensor is unchanged.
- The surplus minimum starts at the deficit minimum's current value, so
  nothing changes until you lower it.

### Fixed
- **Price chart: today's last price was drawn across all of tomorrow**
  while tomorrow's prices weren't published yet. apexcharts-card stretches
  the last value of an area series to the end of the chart by default;
  the card now turns that off (`extend_to: false`). Copy the updated
  `dashboard/price_apexcharts_card.yaml` into your dashboard.

## [0.4.1] - 2026-09-26

### Changed
- **The transport tariff is now the integration's own "Transport tariff"
  number entity** (on the ESS Manager device, EUR/kWh, default 0) instead
  of an entity you pick on the first page of setup/Configure. At 0 nothing
  changes; once the tariff is known, enter it there. 0.4.0 went out with
  the earlier setup field by mistake - if you picked a tariff entity there,
  enter its value in the new number entity instead.

## [0.4.0] - 2026-09-26

### Added
- **Grid transport tariff.** The Netherlands is moving to a per-kWh grid
  transport tariff that depends on the month and hour, paid only on energy
  you buy. Pick an entity with the base tariff (sensor, number or
  input_number, same unit and VAT basis as your price sensor) on the first
  page of setup/Configure, and every buy decision uses **price + (tariff x
  factor)**: the low charge window, the full-charge balancing window, the
  negative price trigger and the spike plan's charge side. Sell decisions
  keep the plain price. The factors (the current draft table) come with
  the integration in `transport_factors.json`. Leave the field empty or
  set the tariff to 0 until it's known - nothing changes then; an
  unavailable tariff counts as 0.
- Status sensor attributes `all_buy_price` (buy price per 15-minute unit)
  and `transport_tariff` (the tariff in use). The Status state is
  unchanged.
- Price chart (`dashboard/price_apexcharts_card.yaml`): the transport part
  in purple on top of the price blocks, not over sell/export windows.
  Copy the updated card into your dashboard.

## [0.3.6] - 2026-09-26

### Fixed
- **Price chart (`dashboard/price_apexcharts_card.yaml`): the price blocks
  were drawn at the wrong height as soon as a price was negative.** The
  chart used stacked columns, and ApexCharts (inside apexcharts-card) then
  draws every column series after the first one from the bottom of the
  chart instead of from 0 - so today's and tomorrow's prices were shown
  about 0.05 too low while the sell block was right, which made the sell
  block look shifted up. The prices are now drawn as stepped blocks
  (area, stepline) that start at 0, with negative prices below the 0 line.
  Copy the updated card into your dashboard to get the fix; the
  integration itself is unchanged.
- README: the price chart screenshot shows the new stepped blocks.

## [0.3.5] - 2026-09-26

### Changed
- **A new statistic or sensor no longer makes the usage forecast 0 kWh
  for a week.** The forecast averages the same hour on the same weekday
  over the last weeks, and an hour was only used if every statistic had
  data for it - so a statistic younger than a week (for example a new
  battery meter in the Energy dashboard, or a new consumption sensor) made
  the whole forecast 0 kWh, and the plans assumed the house used nothing.
  Now an hour without a usable week uses the same clock hour of the last
  days instead (with one day of history: yesterday's hour). Only with less
  than a day of data is an hour still counted as 0 kWh.
- **Usage forecast history sensor** (diagnostic): `OK`, `Short history` or
  `No history`, with the hour counts as attributes. A change is logged
  once, and while more than half of the forecast has no history a Repairs
  notice appears, which disappears by itself. The Status sensor (and so
  your automation) is not affected.

## [0.3.4] - 2026-09-25

### Changed
- **The grid/inverter setpoint (first page of setup/Configure) now accepts
  a `number` or `input_number`, not only a sensor.** Handy when your own
  ESS automation writes its setpoint into an input_number and you don't
  want the integration to control the battery itself. The value is only
  read (for `Start charge` vs `Actief` in the Status), never written. Its
  unit is respected: an entity in kW is converted to W automatically (no
  unit counts as W).
- **New: choose the polarity of the grid/inverter setpoint.** Right below
  the setpoint on the first page you now pick "Positive = import from the
  grid (battery charges)" or "Positive = export to the grid (battery
  discharges)", so a setpoint that uses the opposite sign is read
  correctly. Existing installations keep "Positive = import", which is how
  it always worked.
- The same choice on the direct-control page now uses this grid wording
  too (it only changed its wording, not what it does).
- Setup and Configure texts cleaned up: no more "new" or "this is how it
  has always worked" references, both polarity questions are called
  "Polarity", and Configure's household consumption page has the same
  explanation as in setup. The README no longer says "as of vX" or "new"
  for features that have been there for a while.

## [0.3.3] - 2026-09-25

### Changed
- README: the installation instructions are rewritten for normal users
  (no more "push this repository to your own GitHub account"), follow the
  current HACS menus, and have "Open in HACS" and "Add integration"
  buttons. No change to the integration itself.

## [0.3.2] - 2026-09-25

### Changed
- **A sale now brings the battery forecast down to 100%, not to just
  under your max SOC.** The max SOC (for example 110%) still decides
  *when* a sale is needed, but the sale itself now sells the forecast peak
  back down to 100%. That way a sale is always a meaningful amount (at
  least 10% of the battery with a 110% max SOC) instead of tiny sales like
  0.2 kWh. The safety buffer still applies, and if
  your max SOC is set below 100% that value stays the target. The
  discharge plan shows the target as `sale_target_kwh`.
- **Entities that have nothing to do are hidden.** Using Home Assistant's
  own "hidden" flag, so they keep working and keep their values, and are
  still on the device page under "hidden entities":
  - the Automatic control switch while direct control is off ("Status
    sensor only");
  - Negative price status / threshold / charge speed while the negative
    price plan is off;
  - Spike status / margin / discharge speed while the spike plan is off;
  - Next full charge in and the full charge interval / max hold / target
    voltage while full-charge balancing is off.
  Switching a plan (or direct control) on in Configure always shows its
  entities again, even ones you hid yourself. Only changes of the setting
  count, so if you unhide something anyway it stays visible, also after a
  restart. The Planned setpoint sensor always stays visible.

## [0.3.1] - 2026-09-25

### Changed
- README: status badges for the validation workflow, the latest release
  and the license, and screenshots of the battery forecast chart, the
  price chart and the status card. No change to the integration itself; this release is
  the first one published after the repository passed the full HACS and
  hassfest validation (needed for the HACS default list).

## [0.3.0] - 2026-09-24

### Removed
- **The two old household usage sources**, deprecated since 0.2.10: an
  existing sensor with h0..h120 attributes, and calculating it from
  hand-picked energy statistics. The usage forecast now always comes from
  your Energy dashboard or from a home energy consumption sensor.
- The leftover "script" direct-control setting from 0.2.14.

### Changed
- **Automatic migration on update.** An installation that still used a
  removed source is switched to the Energy dashboard source automatically
  when the Energy dashboard has a grid source, and Settings > Repairs shows
  a notice asking you to check the forecast (it disappears once you save
  Configure, or when you ignore it). If that's not possible, planning
  pauses and Repairs shows an error until you pick a source in Configure;
  it never plans with zero household usage. Settings that only the removed
  sources used are cleaned up.
- **After updating you can't go back to a 0.2.x version** without removing
  and re-adding the integration: the stored configuration moved to a new
  format (version 2).
- **The repository is smaller:** the original template-sensor YAML
  (`legacy-yaml-config/`) and the maintainer's sync script are no longer
  part of it. Both are still in the git history.

## [0.2.20] - 2026-09-24

### Added
- **MIT license.** ESS Manager is now published under the MIT license
  (see `LICENSE`): anyone may use, change and share it, as long as the
  copyright notice stays with it. No change to the integration itself.

## [0.2.19] - 2026-09-24

### Added
- **Integration icon.** ESS Manager now ships its own icon (a battery
  between the sun and the grid, with charge/discharge arrows), shown in
  Home Assistant 2026.3 and newer and in HACS.
- **Validation on GitHub**: a workflow that runs the HACS action and
  Home Assistant's hassfest on every push, as required for the HACS
  default list. It only checks; nothing is published or changed.

### Fixed
- `manifest.json` keys are now in the order Home Assistant's validator
  requires (domain, name, then alphabetical).

## [0.2.18] - 2026-09-24

### Fixed
- **The adjusted battery forecast (the chart line) showed a running sale
  going deeper than it really does.** Mid-sale it subtracted the full
  rate for every remaining quarter of the window, even when the battery
  was ahead of schedule and would reach its stop target sooner. It also
  counted the house use during the window twice, so the line could show the
  battery dipping below the safety floor when the realistic low point was
  well above it. Now:
  - A running charge/discharge draws only what's left, the distance
    from the battery now to its target level, and nothing once the target
    is reached.
  - Planned and running windows take into account that the stop target
    is a battery level: the house's own use during a sale counts toward
    it (so the line drops a little less), and during a charge it comes on
    top.
  - Only the chart line changes; what the system does is unchanged.

## [0.2.17] - 2026-09-24

### Added
- **Safety buffer** (new number entity, % of battery capacity, default
  5%). A sale never brings the forecast below your min SOC plus this
  buffer: with min SOC 10% and a 5% buffer, sales stop at 15% instead of
  10%. It leaves room for usage or solar to differ from the forecast, so a
  sale doesn't end in buying energy back. Set it to 0 to sell right down
  to min SOC as before.

### Changed
- **Minimum charge target now means the smallest amount any charge
  buys.** Until now it was also a battery level: the low charge plan
  charged up to it, and since 0.2.9 sales stopped at it. Now:
  - Low charge plan: the dip is lifted back to the low threshold, and a
    smaller need is rounded up to the Minimum charge target (never so far
    that a later peak would go over your max SOC and be sold again).
  - Spike plan: a pre-peak top-up smaller than it is skipped (unchanged).
  - Selling: no longer uses it; that's the Safety buffer now.
  - Check both values after updating: the Safety buffer starts at 5%,
    and the Minimum charge target keeps its current value with the new
    meaning.

## [0.2.16] - 2026-09-24

### Fixed
- **A sale could move to a cheaper window just because it sold a little
  more.** When the best-priced window is capped (the battery would
  otherwise drop below the low threshold or Minimum charge target before
  the next solar), the plan also tries selling after that low point. It
  used to pick whichever option sold more kWh. It now picks whichever
  earns more (kWh x the window's average price): a dearer evening wins over
  a cheaper morning that sells slightly more. Whatever the capped sale leaves unsold is
  still surplus, so the next plan after it sells that too, in the best
  window left before the breach.

## [0.2.15] - 2026-09-24

### Removed
- **The "Run a script" option for direct control.** Direct control now
  always sets a number / input_number entity. An installation that had
  chosen a script in 0.2.14 falls back to "Status sensor only" (nothing is
  sent), with a warning in the log; pick a number / input_number entity in
  Configure to turn direct control back on.

## [0.2.14] - 2026-09-24

### Added
- **Direct control (optional).** ESS Manager can now send the
  charge/discharge setpoint to your inverter itself, instead of an external
  automation reacting to the Status sensor. Choose it on the new **Battery
  control** page in Configure:
  - **Set a number / input_number entity** (e.g. your inverter's grid
    setpoint), or **Run a script** that gets `setpoint`, `power_kw`,
    `action` and `reason` as variables.
  - Set the unit (W or kW), the sign convention and the idle value (sent
    as-is, e.g. 0 or -30).
  - Each action uses the speed its plan was sized with (charge,
    discharge, negative price charge, spike discharge), limited to your max
    battery speeds and to the target entity's own min/max.
  - "Status sensor only" stays the default, so nothing changes until you
    switch it on.
- **Safety** around direct control:
  - A new **Automatic control** switch lets you take over by hand at any
    time: it sends idle once, then leaves the target alone.
  - It also sends idle when an update fails (for example the SOC sensor is
    unavailable), when the integration is unloaded or removed, and when
    Home Assistant stops.
  - Changing the target in Configure idles the old one first.
  - A failed send is logged once and shown in the Status sensor, and never
    stops the planning.
- **Planned setpoint** sensor (kW, positive = charge), plus
  `control_action` / `control` attributes on the Status sensor. They show
  what direct control sends, or would send while it's off, so you can
  compare it with your own automation before switching over. When you do
  switch, disable your own ESS automation.
- The setup now ends with the Battery control page(s).

## [0.2.13] - 2026-09-24

### Changed
- **A new installation no longer starts with a full charge.** Until now a
  fresh install with full-charge balancing on (and internal tracking)
  treated the battery as overdue for a balance, so the first thing it did
  was charge to 100%. A new installation now assumes the battery has just
  been balanced: the "days since last full charge" clock starts at 0 on
  setup, and the first full-charge cycle comes after the normal "Full
  charge interval". Existing installations are not affected; their clock
  keeps running as before. If you track this with an external sensor
  (e.g. your BMS), that sensor still decides.

## [0.2.12] - 2026-09-24

### Changed
- **HACS now shows the real release notes when updating.** The GitHub
  release that `sync-and-push.command` publishes used to say only "See
  CHANGELOG.md for details on this release." It now contains that
  version's own section of this changelog, which is what HACS shows in its
  update dialog. Re-running the script for a version that already has a
  release refreshes that release's notes the same way. No change to the
  integration itself.
- **One-time step:** the sync script never overwrites itself, so copy the
  new `sync-and-push.command` from this zip into your ess-manager-ha folder
  by hand (replacing the old one) before running it.

## [0.2.11] - 2026-09-24

### Changed
- **Setup and Configure are split into separate pages** instead of one long
  form:
  1. **Sensors** - name (setup only), battery SOC, price, solar forecast(s),
     grid/inverter setpoint, the usage source, and the full-charge
     balancing switch.
  2. **Usage source page** for the chosen source (Energy dashboard: what it
     found + lookback weeks; consumption sensor: the sensor(s) + lookback
     weeks).
  3. **Full-charge balancing** - only shown when that switch is on: cell
     voltage differential or lowest/highest cell voltage, battery pack
     voltage (required), days-since-full-charge tracking and its sensor,
     and (setup only - it's a number entity afterwards) the target voltage.
  4. **Battery and system** - capacity, normal charge/discharge speed, max
     battery charge/discharge speed, min/max SOC. In Configure only the max
     battery speeds (the rest are number entities).
  5. **Price plans** - a short explanation of the negative price and spike
     arbitrage plans, with their switches.
  No settings were added, removed or renamed, so existing installations
  are unaffected. Saving Configure now keeps settings on pages that were
  skipped (e.g. the full-charge sensors while that plan is off) instead of
  dropping them.

## [0.2.10] - 2026-09-23

### Deprecated
- **Two household-usage sources are deprecated and will be removed in
  0.3.0: "An existing sensor with h0..h120 attributes" and "Calculate it
  from my energy statistics" (hand-picked sensors).** The setup wizard now
  only offers the two supported sources - **the Energy dashboard**
  (recommended, and the new default) and **a home energy consumption
  sensor**. Installations already on a deprecated source keep working
  exactly as before for the rest of 0.2.x; Configure still shows their
  current source (marked "deprecated") so other settings can be saved
  without switching. Home Assistant shows a warning under
  Settings -> System -> Repairs on those installations, explaining how to
  switch; it disappears as soon as a supported source is saved (it's
  re-checked at startup and on every Configure save), and is removed if the
  installation is deleted. A warning is also written to the log.

### Fixed
- **Saving Configure now recomputes the usage forecast straight away.**
  Options changes only refresh the integration (they don't reload it), so
  switching usage source - or changing its entities or lookback weeks -
  kept the old cached forecast until the next hour change.

## [0.2.9] - 2026-09-23

### Changed
- **A planned sale no longer drains the battery right down to the bare low
  threshold.** The high discharge plan's safety cap now keeps the forecast
  after the sale at or above the higher of the low threshold and the
  **Minimum charge target** - the same level the low charge plan tops the
  battery back up to. Before, a sale could be sized to land exactly on the
  low threshold, so any forecast error (a bit more evening usage, a bit
  less morning solar) pushed the battery under it and made the low charge
  plan buy energy back - possibly the energy it had just sold. No new
  setting: it reuses the existing Minimum charge target. If that's set at
  or below the low threshold, nothing changes. New plan field
  `sale_floor_kwh` shows the floor in use. README tunables row corrected
  (the low charge plan uses Minimum charge target as a target level, not a
  minimum session size). 2 new tests (125 -> 127).

## [0.2.8] - 2026-09-23

### Changed
- **The statistics-based usage forecast is now recomputed exactly once per
  hour**, on the first cycle after the hour changes. v0.2.7 added the
  hour-change refresh but kept the old 55-minute age limit as well, which
  caused a second, pointless recalculation around xx:55 (same hour, same
  inputs, same result). Nothing the forecast depends on changes within an
  hour, so the age limit (`USAGE_FORECAST_RECALC_MINUTES`) is removed.
  No change in results - just one database query per hour instead of two.

## [0.2.7] - 2026-09-23

### Fixed
- **The statistics-based usage forecast ran one hour behind for most of
  every hour.** It's cached and recomputed at most every 55 minutes, but the
  array is anchored to the hour it was computed in (h0 = that hour). Reused
  after the clock moved into the next hour, every value landed one hour
  early (the value of the previous hour at h0). This shifted usage an hour against the solar forecast in every
  battery forecast and plan built from it. Affects all three
  statistics-based sources (manual calculated, consumption sensor, Energy
  dashboard) and has been there since the calculated source was added. The
  cache is now also refreshed as soon as the hour changes; that's safe to
  do right at the top of the hour, because the forecast only looks at the
  same hour one or more weeks back. 3 new tests (122 -> 125).

## [0.2.6] - 2026-09-23

### Fixed
- **The high discharge plan's low-threshold cap counted low points that
  happen before the sale.** It limited how much could be sold by the lowest
  point anywhere in the planning horizon - but selling only lowers the
  battery from the moment of the sale onward, so a low point earlier than
  the sale can't be affected by it - an early-morning low point could cap an
  evening sale to a fraction of the surplus. The cap now uses the
  lowest point from the sale's own hour to the end of the horizon (still
  including hours after the peak - with a max SOC below 100% the peak isn't
  clipped, so the sold energy really is missing from later hours too).
  Because the amount and the time depend on each other, it starts from the
  full surplus and shrinks it until the window it lands in is safe. If the
  best-priced window is capped by a low point right after it, it also tries
  selling only after the lowest point before the breach, and uses that if
  it can sell more. New plan field `low_point_after_sale_kwh`. A low point
  after the sale still caps it exactly as before. 3 new tests (119 -> 122).

## [0.2.5] - 2026-09-23

### Fixed
- **The low charge plan sized its charge against the first hour the
  forecast dipped under the low threshold, not the lowest point of that
  dip.** The forecast could first cross the threshold just below it, so the
  plan scheduled a tiny "charge" - while the same dip kept falling for
  hours before solar recovered it, so the battery would have run empty
  overnight. `compute_low_charge_plan` now finds where the
  dip ends (the forecast climbing back to the threshold, or the end of the
  horizon) and sizes `deficit_kwh`/`target_kwh` against the lowest point
  in between; the deadline (`breach_unit`) is still the first crossing, so
  the charge still has to be in before the battery first runs short. A
  separate, later dip is not lumped in - it gets its own plan once this
  one is behind us. The plan gains a `dip_min_kwh` field showing the low
  point it sized against. This first-crossing sizing came straight from
  the original template sensor. 3 new tests (116 -> 119).

## [0.2.4] - 2026-09-23

### Added
- **Fourth household-usage source: "Calculate it using the entities from my
  Energy dashboard".** The same energy-balance calculation as the existing
  "Calculate it from my energy statistics" option (solar + grid import +
  battery discharge - grid export - battery charge, averaged over the same
  hour/weekday), but the grid, solar and battery statistics are read live
  from Home Assistant's own Energy dashboard configuration instead of being
  picked by hand - re-read about once an hour, so edits in the Energy
  dashboard carry over automatically. Handles both shapes HA has used for
  grid sources (the older `flow_from`/`flow_to` arrays and the current one
  entry per grid connection), any number of grid connections/solar arrays/
  batteries, and external statistics (e.g. `tibber:...`); gas, water and
  device-level entries are ignored. The setup/Configure step shows exactly
  which statistics were detected and refuses to continue if the Energy
  dashboard has no grid import configured; the Status sensor gains
  `usage_source` and `energy_dashboard_sources` attributes so what's
  actually in use can be checked live. Reading the Energy dashboard uses an
  internal Home Assistant interface, so any failure to read it is logged
  and the last good forecast is kept rather than failing the update.
  Added alongside the existing three options (none removed yet) so it can
  be verified first. The manual "calculated" option's battery fields are
  unchanged; internally the battery terms now also accept lists (needed
  for multiple Energy-dashboard batteries). 6 new tests (110 -> 116):
  legacy and current Energy-dashboard shapes, unreadable/empty config,
  duplicate/blank handling, same result as the equivalent hand-picked
  config, and multiple batteries summed.

### Fixed
- **Energy statistics are now always read in kWh.** The recorder statistics
  fetch used by all three statistics-based usage sources didn't request a
  unit, so a sensor reporting in Wh (or MWh) was read in its own unit -
  1000x off from the kWh everything downstream assumes. Now asks the
  recorder to convert to kWh.

## [0.2.3] - 2026-09-22

### Fixed
- **The battery/SOC forecast (`battery_forecast_adjusted`) charted a
  discharge or charge plan's full per-unit rate for its whole committed
  window, instead of the plan's real, intended amount - producing a
  phantom overshoot/undershoot on the forecast and dashboard that never
  actually happens.** A genuine `high_discharge_plan` target of a tiny
  amount (against a fast discharge speed that moves several kWh per
  15-minute unit) showed up on the SOC forecast as a drop of a whole unit reaching below
  `low_threshold_kwh` - looking like the discharge plan was creating an
  undershoot before the far-future price peak it was scheduled against.
  Investigating confirmed the plan's own sizing was already safe (the
  existing `max_safe_surplus` cap in `compute_high_discharge_plan` already
  limits how much surplus can be sold so the raw forecast's own low point
  can't be pushed under `low_threshold_kwh` - which is exactly why the real
  target came out tiny and safe); the bug was entirely in
  `compose_forecast_adjusted` assuming the full configured rate gets
  delivered for the whole rounded-up unit, rather than the plan's own
  `target_kwh`. Since v0.2.2's live target-energy stop now halts the real
  hardware at `target_kwh` (not the whole unit), the forecast needed the
  same correction to match reality: `compose_forecast_adjusted` now derives
  each plan's per-unit rate from `target_kwh` spread evenly over its own
  committed window, so the total delta by the window's end always equals
  the plan's real, intended amount - not an inflated, whole-unit-rounded
  one. Applies to both the low charge plan and the high discharge plan;
  `compute_full_charge_plan` is unaffected (it stops on live SOC, not a
  per-unit floor, so it never had this overshoot to begin with). 2 new
  tests (108 -> 110): an undersized discharge plan and an undersized
  charge plan each chart only their real `target_kwh`, not their much
  larger effective per-unit rate.

## [0.2.2] - 2026-09-22

### Added
- **Live target-energy stop, alongside the existing timer, for the low
  charge plan and the high discharge plan.** Every plan window is sized in
  whole 15-minute price units at the full configured charge/discharge rate
  (`math.ceil(...)`), so a genuine need smaller than one unit's capacity
  finishes well before the unit's 15 minutes are up - continuing to discharge at full rate for the
  rest of the window sold off far more stored energy than intended, an
  overshoot that can force buying back energy later at a worse price.
  Rather than only ever stopping when the window's own timer runs out,
  `compute_low_charge_plan` and `compute_high_discharge_plan` now also
  compute a `target_energy_kwh` the moment a window is found (the battery
  level, plus or minus the plan's own sizing, that corresponds to "target
  reached") and `compute_system_status` reports **Stop** the instant the
  live battery level (`battery_now_kwh`) crosses it - whichever of the two
  triggers, timer or target, comes first. Once crossed, `target_reached`
  latches permanently for the rest of that window (checked here, not
  recomputed live) so a brief post-stop dip or bounce in the setpoint
  readback can't flip the status back to "Actief"/"Start charge" (or the
  discharge equivalents) and reopen a session that already finished. 6 new
  tests (102 -> 108): both plans latch `target_reached` once the target is
  crossed mid-window, both keep the latch even when a later reading moves
  back the other way, and `compute_system_status` reports "Stop" for both
  once latched.
- **Scoped out for now:** the spike plan and the negative-price plan have
  the same whole-unit overshoot risk, but their *entire* plan (both the
  charge leg and the discharge leg) locks in the moment it's first found -
  which can be hours or days before either leg's own window actually
  begins - so a naive single anchor taken at lock-in time would use a
  stale battery reading for whichever leg runs later. The negative-price
  plan additionally reuses its `discharge_needed_kwh` field name for the
  already-whole-unit-quantized amount rather than the true continuous
  need, which would need a new field before a target could be anchored
  correctly. Left as a follow-up.

## [0.2.1] - 2026-09-22

### Added
- **Spike plan skips a sub-minimum pre-peak top-up instead of scheduling it.**
  Before its price-spike discharge, the spike plan tops the battery back up
  to full if the forecast expects a small natural dip beforehand (so
  there's more to sell at the peak price) - a small top-up could show up as a real "Start charge" trigger and a real
  entry on the charge sensors, purely to counteract a forecasted dip that
  small. `compute_spike_plan` now takes the same **Minimum charge target**
  value the low charge plan already uses, and if the forecasted gap is
  smaller than it, treats the battery as "close enough to full" and
  schedules nothing - no charge window, nothing on `charge_start_time`/
  `charge_stop_time`/`charge_energy_kwh`, no "Start charge" status. Applied
  differently than in the low charge plan, deliberately: there, the value
  raises the *target level* charged up to (the spike plan's target is
  already the top of the battery, so there's no floor to raise); here it's
  a floor on whether the resulting top-up is worth doing at all. The
  discharge side is unaffected - its sizing was already independent of the
  charge top-up. 2 new tests (100 -> 102): a sub-minimum gap is skipped
  entirely (zero-length charge window), a gap just above the minimum still
  schedules a real charge.

## [0.2.0] - 2026-09-22

### Changed
- **No functional change from 0.1.35** - this release exists to mark the
  switch to actually-published GitHub Releases. Every version up through
  0.1.35 was pushed to GitHub but never had a matching Release cut for it
  (that was previously a separate, manual "GitHub -> Releases -> Draft a
  new release" step - see the old wording in the README/this file's
  header - which never actually got done), so HACS had no release to
  compare against and could only fall back to tracking raw commits on the
  default branch, missing every one of those 36 pushes as a proper
  "update available."
- `sync-and-push.command` now cuts the release itself: after pushing, it
  reads the version straight out of `manifest.json`, checks GitHub for a
  release already tagged `vX.Y.Z`, and if there isn't one, publishes it
  via the GitHub API using the same personal access token macOS Keychain
  already has saved for the push - no separate manual step anymore.
- Renumbered to 0.2.0 (rather than continuing as 0.1.36) simply to mark
  this as the first version with a real release behind it. Versioning
  continues in 0.0.1 steps from here (0.2.0 -> 0.2.1 -> 0.2.2 -> ...),
  exactly as before.

## [0.1.35] - 2026-09-22

### Fixed
- **`sensor.ess_manager_status` could stay stuck on "Standby" right at a low
  charge plan's own start time**, if the spike plan happened to still be
  "active" (waiting on a later discharge phase, or - as in the reported
  case - reduced to a zero-length/zero-kWh no-op charge window) with
  neither its own charge nor discharge window currently applicable.
  `compute_system_status`'s spike branch unconditionally returned "Standby"
  in that gap instead of falling through to check the low charge plan below
  it - the same root cause already fixed in `display.charge_display`
  (v0.1.30) and the dashboard charts (v0.1.31), just never carried over to
  this function, and never covered by this suite's existing
  `compute_system_status` tests (none of which included an active spike
  plan). Fixed by letting the spike branch fall through instead of
  returning early when neither of its own windows currently applies. 3 new
  tests (97 → 100): the regression itself, plus confirming the spike
  plan's own charge and discharge windows still correctly take priority
  when genuinely current.

## [0.1.34] - 2026-09-22

### Added
- **A second, independent trigger for entering the full-charge plan's
  holding phase**: SOC reaching 99.5% (unchanged) or the battery pack's
  own measured voltage getting within 1.0V of the configured full-charge
  target voltage - either one on its own is now enough. SOC (coulomb
  counted on most BMS/inverter setups) can drift over time, so pack
  voltage gives the plan a second, independent way to notice a genuinely
  full battery even when SOC under- or over-reports, and start commanding
  a charge setpoint before household loads can erode a battery that's
  really already full. This 1.0V margin only decides when *holding
  starts* - it's deliberately much looser than the existing 0.1V margin
  used to confirm genuine balance, so it never lets balance_confirmed
  (which still requires real SOC>=99.5%, alongside the cell voltage
  differential and the stricter 0.1V pack-voltage check) fire on voltage
  alone. See the README's "Full-charge balancing" section for the updated
  spec.

## [0.1.33] - 2026-09-21

### Added
- **Choice of "days since full charge" tracking source** for the full-charge
  balancing plan, alongside the existing `Enable periodic full-charge
  balancing plan` toggle (in both the initial setup flow and the
  integration's Options): track it internally (the original, still
  default, behavior), or read it directly from an external sensor that
  already tracks it - e.g. a BMS's own "days since full charge" entity,
  which resets to 0 the moment it observes a genuine full charge. Selecting
  the external-sensor option requires picking that sensor, validated the
  same way `CONF_BATTERY_VOLTAGE_ENTITY` is required alongside the plan
  itself. A missing/unavailable external sensor falls back to treating a
  full-charge cycle as due, matching the existing "never observed full
  yet" bootstrapping behavior. See the README's "Full-charge balancing"
  section for details.

## [0.1.32] - 2026-09-21

### Fixed
- **The charge/discharge start/stop time sensors could show an off-grid
  minute** (e.g. "19:08" instead of "19:00"/"19:15"), drifting by a
  couple of minutes between updates. `display._format_time` was adding
  the whole-15-minute-unit offset to the coordinator's exact wall-clock
  timestamp at recalculation time (e.g. 19:23:07) rather than to the
  start of the current price unit (19:15) - so every displayed time
  inherited whatever odd number of minutes "now" happened to be past the
  last quarter-hour. `now` is now floored to the current unit's start
  before the offset is applied. 1 new test (93 → 94).

## [0.1.31] - 2026-09-21

### Fixed
- **The dashboard charts could hide a genuinely upcoming charge plan
  behind a spike plan's already-past charge window** - the same root
  cause as 0.1.30's `charge_display` fix, but in the two chart YAMLs'
  own JavaScript. `dashboard/price_apexcharts_card.yaml`'s "Buy" series
  and its combined "Today's/Tomorrow's prices" series, and
  `dashboard/battery_forecast_chart.yaml`'s "Buy" series, all picked the
  spike plan's `charge_start_unit`/`charge_end_unit` for as long as
  `spike_plan.active` was true - which, like `charge_display`, is true
  for the plan's entire charge-through-discharge lifecycle - instead of
  checking whether the charge window itself had already passed. Once a
  spike's charge window ended but its discharge window hadn't started
  yet, the chart kept highlighting the stale charge window and never
  fell through to show a genuinely upcoming low charge plan. Fixed by
  additionally requiring `curUnit < spike.charge_end_unit` before using
  the spike plan for the buy window (the sell/discharge side was already
  correct, since `spike_plan.active` only stays true while the discharge
  window is still ahead). The price chart's Sell highlighting is
  unaffected.

## [0.1.30] - 2026-09-21

### Fixed
- **The charge sensors (`charge_energy_kwh`/`charge_start_time`/
  `charge_stop_time`) could show a spike plan's charge window well after
  it had already passed.** `display.charge_display`'s spike branch was
  gating on the spike plan's `discharge_end_unit` (the same check
  `discharge_display` correctly uses for the *discharge* side) instead of
  its own `charge_end_unit` - so for the entire gap between a spike
  plan's charge window ending and its later discharge window starting,
  the charge sensors kept echoing the now-stale charge window instead of
  falling through to the low charge plan (or showing nothing). Now checks
  `charge_end_unit`, matching the pattern already used for the negative
  price plan's own charge branch just above it.

## [0.1.29] - 2026-09-21

### Changed
- **`dashboard/battery_forecast_chart.yaml`**'s chart height reduced from
  300px to 270px.

## [0.1.28] - 2026-09-21

### Changed
- **`dashboard/entities_card.yaml`** gained a third `multiple-entity-row`
  line, "Price alerts", showing `sensor.ess_manager_spike_status` and
  `sensor.ess_manager_negative_price_status` side by side (Spike /
  Negative), alongside the existing Charge and Discharge lines.

## [0.1.27] - 2026-09-21

### Added
- **A new `sensor.ess_manager_negative_price_status` sensor**, mirroring
  the existing `sensor.ess_manager_spike_status`: shows "Active (below
  €<threshold>, <achievable charge> kWh)" while the negative price plan
  is active, "Inactive" otherwise. The negative price plan previously had
  no standalone status sensor at all - only `spike_plan` did.

## [0.1.26] - 2026-09-21

### Changed
- **`number.ess_manager_maximum_soc`** now ranges 50-150% (was 0-150%). The
  setup/options-flow field for the same underlying value (Maximum SOC %)
  is now bounded 50-150 as well, so the one-time setup form and the live
  dashboard entity can never disagree.
- **`number.ess_manager_minimum_charge_target`** now ranges 0-10 kWh (was
  0-100 kWh) - a much more usable slider step for a value that's realistically
  only ever a few kWh.

## [0.1.25] - 2026-09-21

### Changed
- **The price dashboard chart (`dashboard/price_apexcharts_card.yaml`) no
  longer needs its own separate reference to your Nordpool (or similar)
  price sensor.** The chart can pull price data straight from `sensor.ess_manager_status` instead, since the integration
  already imports it from Nordpool during its own update cycle:
  every series now reads `sensor.ess_manager_status`'s own `all_price`/
  `current_price_unit` attributes directly, converting each array index to
  a timestamp the same way the battery forecast chart already converts
  plan-window unit indices to timestamps (`now + (i - current_price_unit) *
  15min`), and comparing plan windows by unit index directly instead of
  first converting everything to milliseconds via a locally-reconstructed
  "midnight". Added a new `today_price_units` attribute to `sensor
  .ess_manager_status` (the length of today's own price list) so the chart
  can split `all_price` back into its today/tomorrow halves by index
  exactly, without guessing a 96-unit boundary that would be wrong on a DST
  transition day. The card's setup comment now only asks you to replace
  `sensor.ess_manager_status`'s entity_id - no second price-sensor
  placeholder to fill in.

## [0.1.24] - 2026-09-20

### Fixed
- **Race condition that could silently skip a genuinely-due holding phase.**
  `coordinator.py` used to reset `_last_full_reached` (and thus the "days
  since last full charge" clock) the instant raw SOC crossed 99.5%,
  computed *before* calling `compute_full_charge_plan` each cycle. On the
  exact cycle a due, waiting-on-solar plan's SOC first crossed 99.5% (a
  `relying_on_peak_unit`-style scenario), that same-cycle reset could flip
  the plan's own `due` check to `False` before it ever got a chance to
  enter `holding` - silently skipping the whole balance cycle. The reset
  now happens strictly *after* `compute_full_charge_plan` runs, and only
  when its own output says balance was genuinely confirmed (see
  `balance_confirmed` below) - never from an independent, earlier SOC
  check.

### Added
- **Full-charge balancing reworked for two situations.**
  `compute_full_charge_plan` and `compute_system_status` now handle both:
  - *Nothing due, but the battery reaches 100% anyway* (typically solar
    alone) - nothing is forced. The plan quietly checks all three
    confirmation legs (below) every cycle in the background and, once
    satisfied together, reports `balance_confirmed: true` so
    `coordinator.py` can reset the interval clock without ever starting an
    active plan.
  - *A full balance is due* and the plan is waiting on a forecasted solar
    peak - unchanged up to the point SOC reaches 99.5%, at which the hold
    phase starts exactly as before. What's new: `compute_system_status`
    now reports `Start charge` for the **entire** holding duration,
    instead of only once the setpoint readback ramps up past
    `charge_engaged_at` (previously `Balancing` in between). Solar alone
    can hold the battery at 100% with zero grid setpoint ever needed, so
    the old setpoint-based check could show a stuck `Start charge` (or
    never show any indication a hold was even active). `Balancing` is
    retired as a `Status` state - it was never an automation trigger to
    begin with (see `dashboard/automation_example.yaml`), purely cosmetic.
    `Start charge` is the actual signal external automations react to, so
    keeping it up for the whole hold is what actually prevents household
    loads from eroding the SOC while the cells finish balancing.
- **Third confirmation leg: battery pack voltage vs. a new adjustable
  target-voltage `number` entity.** On top of SOC (>=99.5%) and the cell
  voltage differential, "genuinely balanced" now also requires the
  battery's own pack voltage (a new required-alongside-the-full-charge-plan
  entity, `battery_voltage_entity`) to be at or above a new
  `full_charge_target_voltage` `number` entity's value, minus 0.1V. Unlike
  the fixed hardware properties added in earlier versions
  (`max_battery_charge/discharge_speed_kw`), this target voltage is meant
  to be tuned live from a dashboard, so it follows the ordinary
  seed-value + `number`-entity pattern, defaulting to 55.2V (a 48V-class
  LiFePO4 pack, fully charged) - adjust it to your own pack's actual
  full-charge voltage after setup. A missing reading on either the
  battery-voltage sensor or the cell-voltage-differential sensor is always
  treated as "not yet confirmed," never as satisfied.
- **A timed-out hold no longer immediately re-forces another hold.** If
  the "Full charge max hold" safety timeout elapses without ever
  confirming balance, the plan now defers to the same forward-looking
  logic used before any charge was ever forced: if a genuine future solar
  peak is still expected to reach the overshoot ceiling on its own, it
  quietly waits for that (still passively checking for balance
  confirmation the whole time); if not, the charging logic schedules a
  fresh grid-charge session at the cheapest available window instead. A
  new internal `retry_after_timeout` flag (not user-facing) is what
  prevents the very next evaluation from shortcutting straight back into
  `holding` just because SOC still happens to be >=99.5%.
- New `battery_voltage` attribute on `sensor.ess_manager_status`, exposing
  the raw reading alongside the existing `cell_voltage_differential_mv`.

### Changed
- `battery_voltage_entity` is required during setup (and re-editable from
  **Configure**) whenever the full-charge balancing plan is enabled -
  validated the same way `solar_forecast_entities` already is
  (`battery_voltage_entity_required`).

## [0.1.23] - 2026-09-20

### Added
- New `Status` sensor state, `Awaiting solar (full charge)`, for a real gap
  where `sensor.ess_manager_status` showed plain "Standby" while
  `full_charge_plan.active` was `false` but `relying_on_peak_unit` was set -
  i.e. the full-charge plan had correctly concluded a genuine future solar
  peak (well past the overshoot ceiling, days out) would reach the ceiling
  on its own, so nothing needed buying - but that conclusion
  was completely invisible on the dashboard, indistinguishable from
  "nothing planned at all."
  - `compute_system_status` (`plans.py`) is now a thin wrapper around the
    previous logic (renamed `_compute_system_status_raw`): whenever the
    raw result would be exactly `"Standby"` *and* `full.relying_on_peak_unit`
    is set with `full.active` still `False`, it returns
    `"Awaiting solar (full charge)"` instead. This only ever replaces a
    genuine "nothing else going on" `Standby` - it never overrides a real
    in-progress action from another plan (verified with a dedicated test:
    a low-charge-plan window actively engaged still reports `"Actief"`
    even with `relying_on_peak_unit` set at the same time).
  - Added to the `Status` sensor's documented state list in the README,
    alongside `Full charge scheduled` (added commit 13/v0.1.12, and found
    to have been missing from that same list this whole time - fixed now
    too).
  - Added 2 new tests: the new status shows up when relying on a peak
    with nothing else active, and is correctly *not* shown when a real
    plan (e.g. the low charge plan) is genuinely active at the same time.
    Check count: 77 → 79.
  - No change to `high_discharge_plan`'s own suppression behavior
    (`suppressed_by_full_charge`, added commit 22/v0.1.21) - this is a
    display-only fix, on top of already-correct underlying logic.

## [0.1.22] - 2026-09-20

### Changed
- Max battery charge speed and max battery discharge speed (added in
  0.1.20) are no longer `number` entities. These aren't something to adjust from a live dashboard - they're a fixed hardware
  property (the battery's own physical power limit) - so exposing them as
  a `number` entity that could be nudged in normal use was more than
  needed. They're still set during initial setup, and they remain editable afterward too: through the integration's
  **Configure** (options) screen, the same way entity references
  (`voltage_diff_entity`, `low_cell_voltage_entity`, etc.) are already
  re-editable there, rather than requiring the whole integration to be
  deleted and re-added over a typo or a battery/inverter upgrade.
  - Removed the `NUM_MAX_BATTERY_CHARGE_SPEED_KW`/
    `NUM_MAX_BATTERY_DISCHARGE_SPEED_KW` constants and their two
    `NUMBER_DEFINITIONS` entries from `const.py` - `number.py` needed no
    changes since it's fully data-driven off that list.
  - Added matching `NumberSelector` fields to `EssManagerOptionsFlow`'s
    `init` schema in `config_flow.py` (the setup-time fields in
    `_main_schema` are unchanged).
  - `coordinator.py` now reads `max_battery_charge_speed_kw`/
    `max_battery_discharge_speed_kw` straight from the merged config
    entry (`conf.get(CONF_MAX_BATTERY_CHARGE_SPEED_KW, DEFAULT_...)`)
    instead of `self.get_number(...)`, so an options-flow edit takes
    effect on the next update cycle exactly like the other
    options-editable, non-number config keys.
  - `strings.json`/`translations/en.json` gained labels for the two new
    options-step fields, and the README's tunables section and
    Configuration intro were updated to describe them as a setup+options
    field rather than a `number` entity.
  - No behavior change to the battery energy forecast itself
    (`forecasting.build_battery_forecast`'s capping logic is untouched) -
    only where the two kW values are sourced from changes. Test suite
    unaffected (still 77/77 - none of the changed files are exercised by
    `tests/test_pipeline.py`).

## [0.1.21] - 2026-09-20

### Fixed
- Fixed a real conflict between two plans: the high
  discharge plan (`compute_high_discharge_plan`) could independently sell
  off exactly the future solar surplus the full-charge plan is relying on
  to reach a genuine, sustained overshoot for free. The two plans were
  computed with no awareness of each other - the discharge plan's own
  peak-scan only looks `planning_horizon_hours` ahead (a few days by
  default), while the full-charge plan's peak-scan spans the *entire*
  ~5-day `battery_forecast`. As the timeline advances and a big future
  peak the full-charge plan is counting on slides into the discharge
  plan's shorter horizon, the discharge plan would schedule a real
  discharge at the priciest window before that peak - actual energy
  leaving the real battery - while the full-charge plan kept reading the
  same unadjusted, undischarged forecast and kept concluding "solar
  handles it, nothing to buy." The balance charge the full-charge plan
  was silently counting on would then never actually happen.
  - `compute_full_charge_plan` now returns a `relying_on_peak_unit` field
    (the price unit of the genuine future peak it's anchored to) in both
    the "scheduled" case (buying a partial top-up) and, critically, the
    "skip scheduling entirely" case too (previously that branch just
    returned a bare `{"active": False, "phase": None}`, discarding the
    peak info that made the skip decision safe). `None` for the
    no-future-rise (cheapest-window-anchored) case, which never had this
    conflict to begin with.
  - `compute_high_discharge_plan` gained an optional `suppress_new`
    parameter (default `False`, fully backward compatible): when set, it
    won't schedule a *new* discharge window, but a window already locked
    in and in progress still finishes normally rather than being cut off
    mid-window.
  - `coordinator.py` now computes the full-charge plan first (moved up
    from after the low/high charge plans - it never depended on them),
    and derives `suppress_high_discharge` from it: suppress whenever the
    full-charge plan is actively `charging`/`holding` (discharging then
    would directly fight the charge/hold setpoint), or whenever it's
    relying on a future peak that hasn't happened yet
    (`relying_on_peak_unit` set and still in the future). When suppressed
    this way, `high_discharge_plan` also carries a
    `suppressed_by_full_charge: true` field for visibility on live
    attribute dumps.
  - This is a suppression-only fix (the primary goal): a much larger
    overshoot (e.g. a peak reaching 120%+ against a 110% ceiling) still
    just gets suppressed/curtailed rather than having the discharge plan
    trim the excess back down in a way synchronized to the same peak -
    that's a bigger follow-on feature, deferred for now.
  - Added 6 new tests: `relying_on_peak_unit` is set correctly in both
    the scheduled and skip-entirely cases and left `None` for the
    no-future-rise case; `suppress_new` blocks a brand-new discharge
    window; discharge scheduling is unaffected when `suppress_new` is
    left at its default; and an already-locked-in discharge window
    finishes normally even if `suppress_new` turns on mid-window. Check
    count: 71 → 77.

## [0.1.20] - 2026-09-20

### Added
- Two new setup-time configurables: **Max battery charge speed** and **Max
  battery discharge speed** (kW), seeding two new `number` entities the
  same way battery capacity/charge speed/discharge speed already do.
  These are distinct from the existing "Normal charge speed"/"Normal
  discharge speed" tunables, which are how fast the planning engines
  deliberately charge/discharge *from the grid* - the new pair represents
  the battery's own physical power limit, and only affects the passive,
  solar/usage-driven battery energy forecast
  (`forecasting.build_battery_forecast`), not any of the planning engines.
  When a forecasted hour's solar surplus exceeds the max
  charge speed, only the max charge speed counts toward the battery's
  forecasted energy for that hour (the rest is assumed exported to the
  grid instead); symmetrically, when a forecasted hour's usage deficit
  exceeds the max discharge speed, only the max discharge speed is drawn
  from the battery (the rest is assumed imported from the grid instead).
  `build_battery_forecast` gained two new optional parameters
  (`max_charge_kw`/`max_discharge_kw`, both defaulting to `None` = no
  cap, fully backward compatible) that clamp each hour's net energy
  before it's accumulated - applied to the full-hour-equivalent rate
  *before* the existing partial-current-hour scaling, since that scaling
  only accounts for elapsed time, not the physical power limit. The
  unclamped `net_energy_120h` attribute is untouched, so it still shows
  the raw solar-minus-usage figure for transparency; only
  `battery_forecast` (and everything downstream of it - the low/high/full
  charge plans' peak-anchoring, `battery_forecast_adjusted`, etc.) sees
  the clamped version. Added 5 new tests: the uncapped case is unaffected,
  each cap independently clamps only the hour(s) that exceed it, hours
  already within both limits pass through unchanged, and the cap is
  applied before (not after) the partial-hour scaling. Check count:
  66 → 71.

## [0.1.19] - 2026-09-20

### Fixed
- Fixed a design flaw in v0.1.18's peak-anchored full-charge scheduling:
  when the deficit is anchored to a genuine future peak, the purchased
  top-up window was being scheduled to start *at or after* that peak
  (`search_start = max(cur_unit, anchor_unit)`) - i.e. only once the
  optimal moment had already passed. The peak is where a grid top-up
  should land, combining with solar's own still-rising contribution to
  maximize the real battery's dwell time at true 100% - not a floor to
  wait out. `anchor_unit` is now used as a deadline the window must
  *finish by* (`search_end = min(anchor_unit, len(all_price))`, with the
  search itself starting from right now), mirroring the existing
  `breach_unit` deadline pattern already used by
  `compute_low_charge_plan`/`compute_high_discharge_plan`. The
  no-future-rise (cheapest-window-anchored) case is unaffected - it never
  had a peak-as-floor problem in the first place.
  - `_extend_flat_price_window` gains a new optional `max_end` parameter
    so its flat-price rightward extension also respects this deadline
    instead of potentially growing the window past the peak; left at its
    default (`None`) it behaves exactly as before.
  - Updated the `future_peak_plan` test's expected `start_unit`/`end_unit`
    (previously asserting the window landed *after* the peak at
    `[24, 30)`; now asserts it lands *before/by* the peak at `[0, 24)`,
    recomputed from the actual code rather than by hand) and added two
    new tests for `_extend_flat_price_window`'s `max_end` parameter.

## [0.1.18] - 2026-09-20

### Changed
- The full-charge plan's deficit is no longer always based on the
  battery's level right now. `compute_full_charge_plan` now scans the raw
  (uncapped) battery forecast for its highest point anywhere in the
  forecast horizon (up to ~5 days out):
  - If that peak is genuinely in the future (solar expected to raise the
    battery further), the deficit is anchored to the peak's own
    forecasted level instead of today's, and the charge window is never
    scheduled earlier than when that peak actually happens - buying grid
    energy before a free solar rise would be wasted, even if much
    cheaper prices exist beforehand.
  - If that peak already reaches the same max-SOC-based overshoot
    ceiling used elsewhere for solar headroom (`high_threshold_kwh`, 110%
    by default) - not just a fleeting graze past 100% but a genuine,
    sustained surplus - nothing is scheduled at all. Live SOC crossing
    99.5% (the existing `is_full` check) still drives the holding phase
    on its own, for free.
  - If there's no meaningful future rise (e.g. no solar forecast, so
    today's level effectively already is the peak), the deficit is
    anchored to the battery's own forecasted level at whichever point
    the cheapest available price window actually lands, rather than to
    right now - ordinary usage between now and then still moves the
    number even with no solar in the picture.
  - The deficit reference point itself changed from the nominal 100%
    capacity to the max-SOC overshoot ceiling (`high_threshold_kwh`):
    targeting only 100% would treat the very first instant the forecast
    grazes full as "solar handles it," which usually isn't a real,
    sustained plateau - real physical SOC is still safety-valved to
    never exceed true 100% by the existing `is_full` check regardless of
    this higher reference point.
  - `compute_full_charge_plan`'s `upper_limit_kwh` parameter is renamed
    `high_threshold_kwh` (now passed `high_threshold_kwh` from the
    coordinator instead of the nominal-100% `upper_limit_kwh`), and it
    gains a new required `battery_forecast` parameter (the raw,
    unadjusted solar/usage projection, with no price-driven charging
    baked in). The "scheduled"/"charging" plan dict gains three new
    debug/display fields: `anchor_kwh`, `anchor_unit`, and `peak_kwh`.
  - Added 5 new tests covering all three cases (anchored to a genuine
    future peak and refusing to schedule earlier than it even with
    cheaper prices available first; skipping entirely when the peak
    already reaches the overshoot ceiling; anchoring to the forecasted
    level at the cheapest window when there's no future rise) and
    updated every existing `compute_full_charge_plan` test call for the
    renamed/new parameters (existing tests pass a flat forecast so their
    previously-asserted numbers are unaffected).

## [0.1.17] - 2026-09-20

### Changed
- The full-charge session cap now also floors at a 4-hour-equivalent
  minimum window, expressed in kWh via this session's own
  `charge_speed_kw` (`min_session_kwh = charge_speed_kw * 4`), instead of
  being based purely on 30x the 5-day average hourly usage. This makes
  charge speed itself a factor in whether the cap ever actually binds: a
  fast charger (e.g. 10 kW) can fully charge a typical battery in
  a few hours regardless, so its 4-hour floor (40 kWh) sits above any
  realistic single-session deficit and the cap becomes a no-op there -
  `is_full` remains the real backstop, same as before this cap existed at
  all. A slow charger (e.g. 1.8 kW) would otherwise need 8+ hours for the
  same battery, so its much lower 4-hour floor (7.2 kWh) still lets the
  usage-based cap - or the floor itself, whichever is larger - meaningfully
  spread a large deficit across multiple days. The floor only ever raises
  a cap that would otherwise be shorter than 4 hours; a usage-based cap
  that already implies a longer window is left unchanged. Added three new
  tests covering all three cases (floor irrelevant on a fast charger,
  usage-average cap still binding on a slow charger, and the floor itself
  becoming the binding constraint when usage is very low) and updated the
  existing session-cap tests' expected numbers to reflect the new floor.

## [0.1.16] - 2026-09-20

### Changed
- Reverted 0.1.15's blanket rule that a session-capped full charge never
  gets the flat-price window extension. The session cap's actual purpose: it exists so the *initial* window search doesn't have
  to reach into meaningfully pricier hours just to fit a large deficit's
  `units_needed` into one sitting - not to put a hard ceiling on how much
  energy a session can ever deliver. The flat-price extension can't
  violate that on its own: it only ever grows a window into neighboring
  units within the same 8%/EUR 0.02 tolerance of the window's own average
  price (see `_extend_flat_price_window`) - by construction, never into
  "the expensive part". So if a long, genuinely flat, cheap price valley
  happens to be available right where a capped session lands, it's fine
  - good, even - to use more of it rather than stopping at the bare
  minimum. The extension now applies uniformly again, whether or not a
  session's target was reduced by the cap. Updated the 0.1.15 regression
  test to assert the opposite of what it asserted before (the window DOES
  extend into an available flat valley).

## [0.1.15] - 2026-09-20

### Fixed
- A session-capped full charge (see 0.1.13) could silently deliver far
  more energy than its own cap allowed, driven by the 0.1.13 flat-price
  window extension: a capped session could land on a window more than twice
  as long as needed because a long stretch of near-identical, near-zero prices was available to
  extend into. The extension was designed on the assumption that
  charging longer than strictly needed is harmless, since `is_full`
  would cut a session off the moment the battery actually reached
  100% regardless of how long its window ran - true for an *uncapped*
  session, but not for a capped one: capping intentionally sets the
  target below what would ever reach 100% in this session (that's the
  whole point - spreading a too-big charge across multiple days), so
  `is_full` never fires, and the extended `end_unit` becomes the only
  thing bounding how long the setpoint stays on. A 37-unit window at
  this session's charge rate would have delivered roughly 15 kWh -
  nearly the entire original 13.21 kWh deficit in one sitting, defeating
  the multi-day spread outright. Fixed: a session that actually got
  capped now keeps its tight, `units_needed`-sized window instead of
  being extended; the extension still applies normally to uncapped
  sessions, where it stays harmless. Added a regression test
  reproducing the exact reported scenario (a capped session with a long
  flat-priced valley available to extend into).

## [0.1.14] - 2026-09-19

### Fixed
- Neither dashboard chart actually showed the full-charge plan's window:
  the price chart's "Buy" price highlight and Today's/Tomorrow's-prices
  exclusion logic were updated for it back in 0.1.12, but the battery/
  energy forecast chart (`dashboard/battery_forecast_chart.yaml`) never
  was, and separately, the underlying `battery_forecast_adjusted`
  attribute that its "SOC new" line is drawn from never factored the
  full-charge plan into its math at all - only the low/high charge plans
  did. So even a correctly-updated chart would have shown a flat line
  straight through a scheduled or in-progress full charge. Fixed both:
  `plans.compose_forecast_adjusted` now also takes the full-charge plan
  and adds its charging-phase energy the same way it already does for the
  low charge plan (over the plan's own `start_unit`/`end_unit`), and
  `battery_forecast_chart.yaml`'s "Buy" area highlight now checks the
  full-charge plan first, same priority order as the price chart.
- The full-charge plan's "holding" phase (waiting for the cells to
  balance after reaching 100%, up to `full_charge_max_hold_minutes`) was
  invisible to the forecast entirely - the battery genuinely sits pinned
  at 100% during that wait rather than declining with usage like it
  normally would, but nothing modeled that. `compute_full_charge_plan`'s
  "holding" phase result now also carries `hold_start_unit`/
  `hold_end_unit` (an estimate of the hold's span, from when it started
  to `max_hold_minutes` later - the real end is still decided live, by
  voltage balance or the timeout), and `compose_forecast_adjusted` pins
  the forecast to the battery's full capacity across that range instead
  of applying a delta. `battery_forecast_chart.yaml` also gained a
  separate "Balancing" band using the same fields, so the chart doesn't
  look like the charge window just ends with nothing explaining the flat
  100% line that follows it.
- Along the way, `battery_forecast_adjusted` was being computed before
  the full-charge plan even existed for the cycle (the full-charge plan
  was computed further down in `coordinator.py`) - reordered so the
  full-charge plan is computed first; it doesn't depend on anything from
  the low/high charge plans or `forecast_with_spike`, so this only
  changes what the forecast can see, not the full-charge plan's own
  result.

## [0.1.13] - 2026-09-19

### Added
- A cap on how much a single full-charge/balance session commits to, and
  the ability to spread a too-big charge across multiple days/sessions
  instead of one very long window - ported from the same pattern already
  proven in an earlier charge system. A single session's energy
  target is now capped at 30x the home's own average hourly consumption
  over the forecasted next 5 days (a new `session_cap_kwh` attribute on
  `full_charge_plan`), which matters most with a slow charger and a large
  deficit: previously the plan would size one very long single window
  (potentially extending past the known price horizon) and, once started,
  hold the setpoint on indefinitely regardless of price until the battery
  actually reached 100%. Now, if a session's window runs out without
  reaching full, it stops and lets the next cycle plan a fresh session
  against the reduced remaining deficit - since the "days since last full
  charge" tracking only resets once the battery is genuinely full, this
  naturally repeats over consecutive days, each time picking whatever's
  cheapest, until the charge actually completes.
- Once a cheap window is found, the plan now also checks the price
  immediately before and after it and extends the window (in either
  direction, one 15-minute unit at a time) as long as the neighboring
  price stays within 8% or EUR 0.02 of the window's own average price -
  whichever tolerance is easier to satisfy. Same "extend into a flat
  block" idea as that earlier system: it's fine to charge a bit longer
  than the strict minimum if the surrounding price is basically
  unchanged, rather than always stopping exactly at the computed minimum
  duration.

## [0.1.12] - 2026-09-19

### Fixed
- The full-charge balancing plan could be genuinely scheduled or actively
  charging and yet the "Charge amount"/"Charge start"/"Charge stop"
  sensors (and the dashboard's blue "Buy" price-chart overlay) showed
  nothing at all - `charge_energy_kwh`/`charge_start_time`/
  `charge_stop_time` were derived only from the negative-price, spike, and
  low-charge plans; `full_charge_plan` was never wired into that display
  logic, even though it was already wired into `system_status`. On top of
  that, `system_status` itself only special-cased the full-charge plan's
  "charging"/"holding" phases - its "scheduled" phase (a window has been
  picked, but hasn't started yet) fell through to a plain "Standby",
  giving no indication anything was planned. Fixed both: `display.
  charge_display` now takes the full-charge plan as its highest-priority
  input (ahead of the day-to-day cost-driven plans, since a full charge is
  a deliberate, infrequent maintenance action) for its "scheduled" and
  "charging" phases - "holding" isn't a charge window and correctly falls
  through to the other plans instead; `system_status` now reports "Full
  charge scheduled" during the scheduled phase instead of "Standby"; and
  `dashboard/price_apexcharts_card.yaml`'s "Buy" series and Today's/
  Tomorrow's-prices exclusion logic now also recognize the full-charge
  plan's window, with the same priority order, so the chart actually shows
  it.

## [0.1.11] - 2026-09-19

### Fixed
- "Charge amount" and "Discharge amount" showed "Unknown" whenever no plan
  was active, while "Charge start"/"Charge stop"/"Discharge start"/
  "Discharge stop" showed the friendlier "-" placeholder for the exact same
  situation - an inconsistency, not something intentional. They now all
  show "-". The reason the amount sensors couldn't just do this before
  (the v0.1.6 fix) is that they carry a unit of measurement (kWh), and
  Home Assistant raises instead of showing "unknown" if a unit-bearing
  sensor is ever given a non-numeric state like "-". Fixed by hiding the
  unit itself whenever there's nothing to show (a new
  `native_unit_of_measurement` override alongside `native_value`), so "-"
  is safe to report; the kWh unit reappears normally the moment a real
  amount is available again.

## [0.1.10] - 2026-09-18

### Added
- An alternative way to supply the cell voltage differential used by the
  full-charge balancing plan: instead of a BMS that already exposes the
  differential as its own sensor, you can now point the integration at the
  lowest and highest individual cell voltage sensors instead, and it
  calculates the differential itself as (highest - lowest), converted from
  volts to millivolts to match the existing single-sensor convention. Both
  fields are optional and independent of the original "cell voltage
  differential sensor" field - if you already have that configured,
  nothing changes; if you only have per-cell voltage sensors (a more
  common shape for many BMS integrations), you can use those instead. The
  computed value is also now exposed as a `cell_voltage_differential_mv`
  attribute on the Status sensor, so you can see what it's reading.

## [0.1.9] - 2026-09-18

### Added
- A third household usage forecast source: "Use a home energy consumption
  sensor I already have." If you already have a sensor that reports your
  home's total energy consumed (a whole-home energy monitor, for example),
  you can point the integration straight at it instead of deriving
  consumption from the solar/import/export/battery energy balance. This
  sidesteps a real limitation of the calculated option: if those four
  entities don't all update at similar resolution (e.g. a grid meter that
  only reports in coarse 0.1 kWh steps a few times an hour, next to a
  battery sensor updating every couple of minutes), Home Assistant's hourly
  statistics can misattribute a real, continuous energy flow entirely to
  whichever single hour the coarse sensor happened to tick over in -
  producing a noisy, sometimes even briefly negative, per-hour usage
  forecast even though the daily total works out fine. A direct
  consumption sensor has only one term, so there's nothing for it to
  disagree with. Same historical-hour-averaging methodology and lookback
  window as the calculated option, just without the derivation - accepts
  more than one entity if your home's consumption is split across multiple
  monitors/circuits (they're summed together, same as the calculated
  option's import/solar fields).

## [0.1.8] - 2026-09-18

### Fixed
- `sync-and-push.command` failed with "fatal: No configured push
  destination" on every run in a folder whose `origin` remote had never
  been set - which happens for any freshly unzipped folder, since every
  zip is deliberately built with its remote removed (so a GitHub access
  token never ends up embedded in a shipped file), and previously required
  a one-time manual `git remote add origin ...` to fix. The script now
  detects a missing `origin` and adds it automatically, and the push step
  itself sets the upstream tracking branch on every run (harmless once
  already set), which the first push after auto-adding the remote needs -
  no more one-time manual git commands.

## [0.1.7] - 2026-09-18

### Fixed
- Submitting the setup or options form with the grid/inverter setpoint,
  cell voltage differential, or either calculated-usage-forecast battery
  energy field genuinely left blank failed validation with "Entity None
  is neither a valid entity ID nor a valid UUID" - a real, blocking error
  on submit, not just a cosmetic pre-fill issue. The v0.1.4 fix (defaulting
  these fields to `None` instead of `""`) only addressed the *display*:
  voluptuous still substitutes and validates a field's default whenever
  it's missing from the submitted data, and Home Assistant's entity
  selector has no special case for `None`, so it got rejected exactly as
  if `None` were a real (bad) entity ID. All four fields' selectors are
  now wrapped in `vol.Maybe(...)`, which accepts a literal `None` outright
  before validation - confirmed against Home Assistant's own selector and
  form-serialization code that this still renders the normal entity-picker
  widget, it just no longer chokes on being left empty.

## [0.1.6] - 2026-09-17

### Fixed
- The Home Assistant log filled with repeated "Unexpected error updating
  listener" crashes from `sensor.py`, ultimately raising `ValueError:
  Sensor sensor.ess_manager_discharge_amount ... has ... unit 'kWh' ...
  however, it has the non-numeric value: '-'`. Cause: the charge/discharge
  amount, start and stop display sensors fall back to the literal text
  "-" whenever no charge or discharge plan is currently active - a normal,
  frequent state, not an error. Home Assistant treats a sensor's unit of
  measurement (kWh, in this case) as a promise that its state is always
  numeric or `None`, and raises instead of just showing "unknown" the
  moment a unit-bearing sensor reports a string like "-". Fixed by only
  using the "-" placeholder for the genuinely unit-less display sensors
  (start/stop times, spike status text); the kWh/day sensors (battery
  level, charge/discharge amount, next full charge in) now report `None`
  when there's nothing to show, which Home Assistant renders as "unknown"
  without erroring.

## [0.1.5] - 2026-09-17

### Fixed
- Opening the integration's options (the gear icon on the configured hub)
  crashed with a generic "Config flow could not be loaded: 500 Internal
  Server Error" instead of showing the options form. Cause: the options
  flow's `__init__` stored `self.config_entry = config_entry` itself, which
  recent Home Assistant core versions handle automatically after
  constructing the flow - an integration that also assigns it manually
  raises an unhandled exception, which the frontend reports as a bare 500.
  The options flow no longer takes or stores `config_entry` in `__init__`;
  it relies on Home Assistant to set `self.config_entry` for it, same as
  current HA's own guidance for custom integrations.

## [0.1.4] - 2026-09-17

### Fixed
- The optional single-entity fields (grid/inverter setpoint sensor, cell
  voltage differential sensor, and the calculated-usage-forecast's battery
  charge/discharge energy entities) defaulted to an empty string, which the
  Home Assistant frontend's entity picker flags as "Entity is neither a
  valid entity ID nor a valid UUID" even though the field is optional and
  left blank. They now default to no value, so the setup and options forms
  no longer show a false validation error on fields you don't need to fill
  in.

## [0.1.3] - 2026-09-17

### Added
- This changelog, and the versioning policy described above.

## [0.1.2] - 2026-09-17

### Added
- `sync-and-push.command` - a double-clickable macOS helper that syncs the
  newest update zip from Downloads into this folder, commits, and pushes.

## [0.1.1] - 2026-09-16

### Added
- Calculated household usage forecast: the integration can now derive its
  own `h0`..`h120` usage forecast directly from Home Assistant's recorder
  statistics, instead of requiring an external SQL sensor. Supports any
  number of grid import/export and solar production entities (so both
  single- and dual-tariff meters work), with optional battery
  charge/discharge energy entities.

## [0.1.0] - 2026-09-16

### Added
- Initial release: full Home Assistant custom integration, ported from the
  original hand-written `sensor.ess_manager` template sensor - config-flow
  based setup, all five planning engines, every tunable exposed as a
  `number` entity, and restart-durable plan lock-in state.

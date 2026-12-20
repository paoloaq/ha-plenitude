# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[semantic versioning](https://semver.org/).

## [Unreleased]

### Fixed
- **Supplies on other billing accounts.** The integration read only the default billing account of the customer; a
  supply on another account (for example the electricity, when the default account holds a closed gas supply) was
  never offered. The supplies of every billing account are now listed, as the web app does
  ([#24](https://github.com/paoloaq/ha-plenitude/issues/24)).

## [0.7.0] - 2026-12-11

### Added
- **Gas in kWh.** The options of a gas supply have the unit of the consumption: m³ (default, as before) or kWh, Smc ×
  the calorific value (PCS, kWh/Smc, suggested 10.7). The statistic, the sensor of the last month and the cards follow
  the unit; prices and costs stay per Smc. Changing the unit or the PCS rewrites the gas consumption statistic.
  Contributed by [manolobattistadev](https://github.com/manolobattistadev) in
  [#11](https://github.com/paoloaq/ha-plenitude/pull/11).
- **Gas in the cards.** Both cards accept a gas entry: volume in m³ and cost (volume × price per Smc, with the costs and
  the percentages), without bands or categories; the day view says that gas has one value per day. The current bill of a
  gas supply starts from the billing period of its last data, since gas comes about a month late. `plenitude/info` now
  lists the gas entries too, with `commodity`, no band statistics and no categories; a card without `entry` keeps
  showing the first electricity entry, also when a gas entry was created before it. The test harness has a synthetic gas
  supply. Contributed by [manolobattistadev](https://github.com/manolobattistadev) in
  [#10](https://github.com/paoloaq/ha-plenitude/pull/10).
- **Event `plenitude_new_data`** when a sync brings newer data: a new day for electricity, a new month for gas, with its
  consumption, unit and cost, for automations (for example a notification when the gas reading arrives). Not fired by
  the first import, nor again after a restart: the last data announced is kept in the storage of the entry. For gas the
  month is the last one before the current month with a reading, as in the statistics, and the unit follows the
  statistic (m³, or kWh with the gas in kWh). For electricity the day must have all its hours: a day given in part
  (provisional data) is announced once complete, with its whole consumption. Contributed by
  [manolobattistadev](https://github.com/manolobattistadev) in [#12](https://github.com/paoloaq/ha-plenitude/pull/12).

### Changed
- Configuration: the supplies that are not offered (no consumption analysis, for example a new gas supply without a
  reading yet) are listed with the reason ([#6](https://github.com/paoloaq/ha-plenitude/issues/6)). With one of them the
  choice of the supply is shown also for a single supply; when the others are configured the flow says so instead of
  "already configured"; when none is usable, a dedicated error lists them. Contributed by
  [manolobattistadev](https://github.com/manolobattistadev) in [#9](https://github.com/paoloaq/ha-plenitude/pull/9).
- Configuration: an electricity supply without the consumption analysis says how to get it: turn on **Energy Tracker**
  in the Plenitude app (free, electricity with a 2G meter only), then try again after a few minutes (on an account
  without the analysis, the supplies could be added a few minutes after it was turned on). The same hint is in the error
  of an electricity entry whose supply has no analysis, in the warning of the log and in the README (*Requirements* and
  *Troubleshooting*). Gas supplies keep the text they had: Energy Tracker is not for gas. Contributed by
  [paolo-trivi](https://github.com/paolo-trivi) in [#14](https://github.com/paoloaq/ha-plenitude/pull/14).

### Fixed
- A day given by the customer area with only some of its hours stayed incomplete for good: the daily check asked again
  only the days without any hour. Now it asks again the days of the last two weeks that do not have all their hours (23,
  24 or 25); a new answer replaces the stored hours of its day unless it has fewer of them. Contributed by
  [paolo-trivi](https://github.com/paolo-trivi) in [#16](https://github.com/paoloaq/ha-plenitude/pull/16).
- The estimated categories of a day that came after its hours were never imported (the categories were read only with
  new hours, and written only from the first new day). The daily check now reads again the months of the days of the
  last two weeks with consumption but without categories, when the supply has categories. Contributed by
  [paolo-trivi](https://github.com/paolo-trivi) in [#16](https://github.com/paoloaq/ha-plenitude/pull/16).
- Login: Gigya's rate limit (error 403048, too many requests) started the re-authentication and was shown as refused
  credentials, so entering the password again made it worse. It is now a temporary error: the configuration says to wait
  a few minutes, a configured entry tries again later without asking for the password. An account pending registration
  or verification (206xxx) now asks the user instead of signing in with the password at every update; in the
  configuration, server errors (5xxxxx) show *cannot reach the customer area* instead of *credentials refused*.
  Contributed by [paolo-trivi](https://github.com/paolo-trivi) in
  [#17](https://github.com/paoloaq/ha-plenitude/pull/17).
- Gas: when the series got shorter (real days of the current month that the daily view no longer gives, a reading
  withdrawn), the rows after its new last day stayed in the statistics with their old values and sums, and the Energy
  dashboard kept showing them. The statistics are now cleared and rewritten when the last day stored in the recorder is
  after the last day of the series. Contributed by [paolo-trivi](https://github.com/paolo-trivi) in
  [#18](https://github.com/paoloaq/ha-plenitude/pull/18).
- Gas: the customer area gives the m³ measured by the meter, not Smc, while prices and costs are per Smc: the cost and
  the kWh were off by the conversion coefficient C of the bill (Smc = m³ × C). The options of a gas supply have the
  **coefficient C** (Smc per m³, from the bill; 1 by default, as before): the cost is m³ × C × the price per Smc, the
  kWh m³ × C × PCS, also in the sensors, in the cards and in the event `plenitude_new_data`. Changing it rewrites the
  gas statistics. The texts no longer say that a Smc is a m³. Contributed by
  [paolo-trivi](https://github.com/paolo-trivi) in [#15](https://github.com/paoloaq/ha-plenitude/pull/15).
- Gas: a value of the current month (a self-reading, for example) was spread over all the days of the month, future days
  included. The current month is now spread only once it is over; until then only its real days before today are used.
  Contributed by [manolobattistadev](https://github.com/manolobattistadev) in
  [#3](https://github.com/paoloaq/ha-plenitude/pull/3).
- Requests to Gigya and to the customer area had no timeout: aiohttp waits up to 5 minutes and Home Assistant's sessions
  set none, so a request left hanging held the update, or the configuration, for that long. Every request now gives up
  after 60 seconds (15 to connect) and the update is retried later. Contributed by
  [paolo-trivi](https://github.com/paolo-trivi) in [#22](https://github.com/paoloaq/ha-plenitude/pull/22).
- Removing an entry closed only its Gigya login: the session of the customer area stayed open on the portal until it
  expired. The removal now also logs out of the customer area, with the account of the saved supply. Contributed by
  [paolo-trivi](https://github.com/paolo-trivi) in [#23](https://github.com/paoloaq/ha-plenitude/pull/23).

## [0.6.0] - 2026-11-26

### Added
- **Gas supplies.** The configuration offers the gas supplies too (one entry per supply). The customer area gives gas
  one value per month: the integration writes one value per day in m³ (`plenitude:gas_<key>_consumo`), the real days
  where the meter sends them, otherwise the month spread evenly over its days, ready for the gas section of the Energy
  dashboard. With a price per Smc or costs, also the cost (`plenitude:gas_<key>_costo`). Sensors: last month
  available, its consumption and its cost. The cards stay electricity only. Contributed by
  [manolobattistadev](https://github.com/manolobattistadev) in
  [#2](https://github.com/paoloaq/ha-plenitude/pull/2).
- `scripts/prototipo.py gas`: prints the shape of the answers for a gas supply, values masked.

### Fixed
- The energy profile has one entry per commodity, and both carry the POD: the electricity supply could take the
  contract and the house of the gas entry when the server listed it first. The entries are now told apart by
  `clientType`.

## [0.5.4] - 2026-11-24

### Fixed
- Configuration failing with *cannot reach the customer area: …/supplies: HTTP 400* on some accounts. The energy
  profile of the supplies is now asked as the web app does: only when the account has the consumption analysis,
  once for each electricity supply, with the gas supply (if any) in the same request; never for a gas supply alone,
  as until 0.5.3. A supply refused with HTTP 400 no longer stops the others.

### Changed
- When the account has no usable supply, the log describes its supplies without their codes (kind, status,
  household or business, consumption analysis), for bug reports.

## [0.5.3] - 2026-11-24

### Added
- Example dashboard with both cards (`examples/dashboard.yaml`) and its screenshots in the README, light and dark,
  in English and Italian, drawn by `tests/frontend/dashboard.html` with synthetic consumption and the prices and
  costs of a real contract.

### Changed
- Installation: with the **Marketplace** from Home Assistant 2026.11 (HACS is now part of Home Assistant), with HACS
  up to 2026.10; a link that adds the repository to the Marketplace. Installs made with HACS are taken over by the
  Marketplace, nothing to do.
- `tests/frontend/harness.html` and `dashboard.html` share their fake `hass` (`tests/frontend/fake-hass.js`): single
  price, costs per kWh excluded from the percentages, two-monthly costs, power of 6 kW.

## [0.5.2] - 2026-11-24

### Fixed
- Cards missing at random, in the browser and in the companion app, with Home Assistant 2026.10 and older: a
  dashboard showed *Custom element doesn't exist* and the card editor *Custom element not found:
  plenitude-billing-card*, until the page was reloaded, with nothing in the console. The page starts the cards and
  the frontend at the same time, and the first thing the frontend loads is a polyfill that replaces
  `window.customElements` with a new registry: cards defined before it stayed in the old one. The cards now wait
  for the polyfill (or, without it, for the frontend's root element). Home Assistant 2026.11 fixed the order on
  its side (home-assistant/frontend#54444). Reproduced in Home Assistant 2026.9.4 with its frontend, loading slowed
  down: cards missing in 15 page loads out of 15 with 0.5.1, in none out of 15 with 0.5.2.

## [0.5.1] - 2026-11-23

### Fixed
- Cost of the consumption at 0 in the cards (the energy line of the cost breakdown negative, the total equal to the
  periodic costs) after a change of prices or costs. Two causes, both reproduced in the tests with the libraries of
  Home Assistant 2026.9.4:
  - the cost history was rewritten only after the requests to the customer area: when one of them failed, the
    cost statistic stayed with the old prices, or empty if there was no price before. It is now rewritten first,
    from the stored consumption, without the network; the old cost is cleared and the new one queued with nothing
    to wait in between, so that a reload of the entry cannot stop it halfway;
  - the cards read the cost statistic, which is empty for a moment while it is rewritten, and kept what they read.
    They now compute the cost of the consumption from the kWh of each band and the price of its hours given by the
    integration: the same numbers, always consistent with the bands in euro.
- The data version for the cards is a unique identifier instead of a time.

## [0.5.0] - 2026-11-23

### Added
- **Percentage costs** (VAT, for example): a percentage of the energy price and of every other cost, in the cost
  statistic (so also in the Energy dashboard and in the cost sensor) and in the cards, with its own line in the cost
  breakdown. Several percentages add up and do not apply to each other.
- Every other cost can be **excluded from the percentages** (the TV licence fee pays no VAT in the bill).

### Changed
- A cost is added in two steps: name and type, then the amount in the unit of the type (€, €/kWh, €/kW with the
  power of the contract, %) and the exclusion from the percentages.
- `plenitude/info` returns the price of an hour of each band as in the cost statistic (`hour_prices`) and the
  exclusion of every cost.
- Entries without percentages and exclusions keep their cost history: nothing is recomputed by the update.

## [0.4.1] - 2026-11-23

### Changed
- Periodic costs count in full, as entered. Every month carries 1/12 of their euro per year, split among its days,
  also while it is not over; the current bill card counts all the months of the period before it ends (a TV
  licence of 9 euro a month is 18 euro in a two-month bill, not the share of the days so far). Before, they were
  spread over the days up to the last day with data.

### Fixed
- Prices, amounts and power accept a comma or a point for the decimals (`9,15` or `9.15`). They were number fields
  of the browser, which refused or lost the decimal comma depending on the browser; numbers with thousands
  separators (`1.234,56`) are now refused with a clear message instead of being guessed.
- README: what to do when a dashboard shows *Custom element doesn't exist* (page loaded while Home Assistant was
  starting).

## [0.4.0] - 2026-11-23

### Added
- Costs **per kW per month** (the power fee of the bill): amount in euro per kW and, in a second step, the power of
  the contract in kW, suggested from the customer area (`contractPower`). The cards spread them over the days
  like the monthly costs; the current bill card shows the power next to the cost.
- `plenitude/info` returns the data version (it changes when statistics are written) and the euro per year of
  every periodic cost.

### Changed
- Cards: what they read is kept until the integration writes new data, in memory for all the cards of the page
  and in the browser's localStorage across reloads (at most 40 periods). Before, every card read its statistics
  again every 15 minutes, and from scratch whenever Home Assistant re-created the cards: on every reconnection,
  for example when coming back to a tab hidden for more than 5 minutes. Measured in the cards harness, 6 cards
  re-created: 0.3.6 showed *Loading* on 6 and made 6 new requests to the recorder, 0.4.0 none.
- Cards: one request per period for every statistic of the supply, shared by the cards with the same period
  (6 requests instead of 17 in the harness); switching view or unit does not read again. While loading the
  first time a card keeps about its final height.
- Start without the network: the supply found once is stored, so starting Home Assistant and reloading the entry
  (after every change of prices or costs) no longer wait for the customer area. The first sync of each day checks
  the supply again.
- Regular syncs ask only the missing days; before, every day from the first missing one to yesterday.
- First import: three days at a time with a pause after each round (measured on the real customer area, same
  session, rounds interleaved: 15 days in 5-6 s instead of 15 s, same answers, no errors); the last two weeks are
  written at once, so sensors and cards show data in seconds, and the whole history follows. An interrupted first
  import starts again.

### Fixed
- Card picker: names and descriptions in the language of the user's profile. They were computed when the file
  loaded, before the frontend set the language, and could appear in English.
- README: the names of the entities follow the language of the server, not the one of each user.

## [0.3.6] - 2026-11-23

### Fixed
- First import: a day or a month that the customer area refuses with HTTP 400 no longer stops the whole import
  (seen on one account: nothing was imported and the sensors stayed unavailable). A refused day counts as a day
  without data, a refused month only loses its categories; if every day is refused it is still an error.

### Added
- One warning per sync lists the days and months refused with HTTP 400; the error of a sync where every day is
  refused names the first one.

## [0.3.5] - 2026-11-23

### Fixed
- The real cause of *portal refused* (HTTP 401 from the account services) with Home Assistant 2026.9: the portal
  writes `Expires` without the comma after the day, and aiohttp before 3.14.5 then loses the `Path=/` of the
  session cookies, which are no longer sent to the services of the account. The client brings the cookies of
  the portal back to `/`. Checked in the official image of Home Assistant 2026.9.4.
- The explanations of 0.3.2 (User-Agent) and 0.3.4 (too many open logins) were wrong; the sign-out, the pause
  between logins and the sign-out on removal of 0.3.4 stay, as good practice. Texts of the error updated.

## [0.3.4] - 2026-11-22

### Fixed
- The real cause of *portal refused* (HTTP 401 from the account services after a new login): the customer area
  refuses the data to new logins when too many are open on the account, and the integration never closed its
  logins. Version 0.3.2 attributed it to the User-Agent: it was a coincidence, the logins of the tests had just
  expired.
- The configuration closes its login (Gigya and portal, as the web app does on sign-out) also when the portal
  refuses the data.
- When the portal refuses the data also after renewing the session, the integration closes its login and signs
  in again on the next attempt, at most every 15 minutes, instead of keeping a refused login for 30 days.
- Removing the integration closes its login and deletes the stored session.

## [0.3.3] - 2026-11-22

### Added
- Debug log of every request to the customer area: method, host, path with the codes masked, HTTP status, type
  of the answer and, for errors only, the start of the answer. No query strings, no bodies of successful answers,
  nothing from Gigya but the status.
- The messages of the configuration in the log name the version of the integration.

## [0.3.2] - 2026-11-22

### Fixed
- New sign-ins: the customer area accepted the login but refused the data of the account (HTTP 401 from the
  account services, *portal refused* in the configuration). The client presented itself as Chrome 131; it now
  presents itself as a current Firefox, with the `Sec-Fetch-*` headers the browser sends and `Origin` only on
  POST requests. The Firefox version advances by itself over time.

## [0.3.1] - 2026-11-22

### Fixed
- Configuration: when Plenitude accepts the login but the customer area refuses the data of the account, the
  form now says so (*portal refused*) instead of *cannot connect*, and the reason is written to the log (with
  query strings and long numbers removed).

### Changed
- `manifest.json`: category `energy.meters_monitoring`.

## [0.3.0] - 2026-11-22

### Added
- **Costs**: as many as you want, each with a free name, a type (monthly, two-monthly, yearly, per kWh) and an
  amount in euro with at most 6 decimals (negative for discounts). They are configuration subentries, listed under
  the integration with buttons to add, edit and delete them.
  - Costs per kWh are added to the price of every hour: cost statistic, Energy dashboard, sensor and cards. The cost
    history is recomputed when they change.
  - Periodic costs are spread over the days by the cards: gray segment in the charts in euro, and in the totals.
- Current bill card: cost breakdown (energy, then every cost) and periodic costs in the estimate at the end of the
  period.
- Italian and English for the names of the statistics, the title of the entry and the device model (language of
  the server); translated error messages; descriptions of the fields; English names of the categories in the
  cards.
- Diagnostics, without credentials, tokens, POD, supply key, address or consumption values.
- Integration icon (`brand/`, Home Assistant 2026.3 and later).
- Repository files: README in English and Italian, changelog, contributing guide, security policy, license,
  issue templates, GitHub workflows (hassfest, HACS validation, tests on the minimum and latest Home Assistant,
  release).

### Changed
- The cost statistic exists when a price of the energy or at least one cost is configured.
- The cost sensor is now *Consumption cost of the last day* (energy and costs per kWh).
- Title of new entries in the language of the server (*Plenitude luce* or *Plenitude electricity*).
- `manifest.json`: keys in the order required by hassfest, code owner. `hacs.json`: country `IT`.

## [0.2.0] - 2026-11-22

### Added
- Consumption card (`custom:plenitude-consumption-card`): day, week, month or year; total, bands or categories;
  kWh or euro; navigation, tooltips and table.
- Current bill card (`custom:plenitude-billing-card`): billing period from a chosen day (two months or one),
  kWh and cost so far, bands, progress, estimate at the end of the period.
- Websocket command `plenitude/info` for the cards (which statistics and prices exist, no values).
- Compatibility with Home Assistant 2026.9.

## [0.1.0] - 2026-11-22

### Added
- Configuration flow with email and password, choice of the supply, re-authentication.
- Session kept alive without the password for 30 days.
- Long-term statistics: hourly consumption, ARERA bands F1/F2/F3, estimated categories (daily) and cost from a
  single price or prices by band.
- Sensors of the last day with data.

[0.3.1]: https://github.com/paoloaq/ha-plenitude/releases/tag/v0.3.1
[0.3.0]: https://github.com/paoloaq/ha-plenitude/releases/tag/v0.3.0
[0.2.0]: https://github.com/paoloaq/ha-plenitude/releases/tag/v0.2.0
[0.1.0]: https://github.com/paoloaq/ha-plenitude/releases/tag/v0.1.0

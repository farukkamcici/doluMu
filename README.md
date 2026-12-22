# DoluMu

**How full will it be? Hourly crowd forecasts for public transport in Istanbul.**

DoluMu ("is it full?") shows how crowded a metro, tram, Marmaray, Metrobüs, bus or ferry line will be, hour by hour, today
and tomorrow. It also shows disruptions, lifts out of order, stops with the next buses, and a map of the rail network.
Free, no account, in Turkish and English.

**Website: [ibb-transport.vercel.app](https://ibb-transport.vercel.app)** · iOS app: a native app on the same data

![Home page: disruptions, lines by crowding and the rail map](docs/images/home.jpg)

| A line | A stop |
|---|---|
| <img src="docs/images/line.jpg" width="320" alt="M2 with its crowd level now, a quieter hour and the day as bars"> | <img src="docs/images/stop.jpg" width="320" alt="A bus stop with the next arrivals and how full each line is"> |

*Taken on 22 December 2026 with live data.*

## How the data flows

```
  Istanbul's public data          Fetch job                  Server                     Reader
  disruptions, traffic,     ──►   reads the city's     ──►   app API keeps the    ──►   iOS app
  faults, bus lines, stops        open data                  last good answers          website
                                                                  ▲
  weather forecast, calendar ───────────────────────►   engine: forecasts, once a night
```

- **A job fetches.** The city's servers do not answer connections from abroad, so a small job inside Türkiye reads a fixed
  list of public answers and passes them on.
- **The server keeps.** It checks each answer and stores the last good one, so a page does not wait for the city's servers.
  Forecasts are computed once a night for every line and hour, and read from Postgres.
- **App and website read.** They read these small stored answers. Next bus arrivals come from İETT when a stop is opened.

## The forecast

One LightGBM model predicts riders per line and hour from the calendar, the weather and the line's own past, trained on the
city's open hourly ridership data from January 2022 to June 2024. On the three months after that, which it had not seen
(764 lines, 537,198 line-hours), its average error was **15.0%** of the average ridership, against 58.9% for "same as the same hour
last week"; metro 11.8%, Marmaray 8.4%, buses 18.4%. In that test it knew the ridership of the days before, while the live
service has only the history up to 2024 to look back on, so today's error is probably higher and has not been measured.

It is a forecast, not a live count. Levels are relative to each line's own busiest hour, and lines newer than the data, such as
M12, have none.

Every number: [model report](reports/test_explanation_lgbm_transport_v7.md).

## Speed

Measured in December 2026 on the same machine, before and after, as a mid-range phone (1.6 Mbit/s, 150 ms delay, processor slowed four times):

| | Before | After |
|---|---|---|
| Home: first content | 1.3 s | 0.9 s |
| Home: crowd levels visible | 4.6 s | 3.7 s |
| Home: requests / data | 139 / 1,304 KB | 80 / 885 KB |
| Line page: first content | 4.0 s | 0.8 s |
| Line page: crowd level visible | 4.5 s | 3.5 s |
| First stop answer after a server start* | 5.3 s | 1.4 s |

\* The app API alone, on a test machine limited to half a processor, with a stub in place of İETT: İETT's own answer time is not in it.

What brought it: stored answers instead of calls that waited for the city's servers, no font preloads, the map after the text,
and a name lookup in the rail map that cost 464 ms and now costs 3.

## Built with

Python, FastAPI, LightGBM, Polars and Postgres (engine) · Next.js, TypeScript and MapLibre (website) · Hono (app API) · Expo (app).
Map: [OpenFreeMap](https://openfreemap.org), © OpenMapTiles, data from OpenStreetMap.

```bash
cd frontend && npm install && npm run dev      # website
python -m unittest discover -s tests           # engine tests
```

More: [documentation](docs/README.md) · [technical overview](README_TECHNICAL.md) · [model pipeline](ML_PIPELINE_README.md) · [website](frontend/README.md)

Data: İBB Açık Veri, Metro İstanbul, İETT, Open-Meteo, OpenStreetMap. Not affiliated with İBB or the operators. Code: [MIT](LICENSE).

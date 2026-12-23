-- The engine reads no bus timetables any more; the app API has them (repo dolumu-mobile, apps/feed).
-- Keep metro_schedules: the forecasts count a rail line's trains with its last rows (src/api/services/metro_trips.py).
DROP TABLE IF EXISTS bus_schedules;
